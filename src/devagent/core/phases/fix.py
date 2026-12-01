"""阶段 6：修复。Debugger 出根因 → Coder 出补丁 → 复测。

关键的克制：
- 一轮只修一件事，修完立刻回 VERIFY 复测，不攒着一起改；
- 同一错误签名重复出现时记录次数，达到阈值就升级策略或转人工；
- 修不动就 blocked，不在这里无限烧预算。
"""

from __future__ import annotations

from devagent.core.budget import ErrorSigner, StrategyEscalator
from devagent.core.context import RunContext
from devagent.core.phases.common import file_excerpts, repo_map_for, state_brief
from devagent.core.phases.verify import load_failures
from devagent.core.types import (
    EventKind,
    GuardResult,
    Phase,
    PhaseOutcome,
    RunState,
)
from devagent.roles.schemas import PatchPlan, RootCause


class FixPhase:
    phase = Phase.FIX

    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx
        self.signer = ErrorSigner()
        self.escalator = StrategyEscalator()

    async def can_enter(self, state: RunState) -> GuardResult:
        if state.fix_round >= state.budget.max_fix_rounds:
            return GuardResult(
                ok=False,
                reason=f"修复轮次已达上限 {state.budget.max_fix_rounds}，转人工",
            )
        return GuardResult(ok=True)

    async def run(self, state: RunState) -> PhaseOutcome:
        failures = load_failures(self.ctx)
        if not failures:
            return PhaseOutcome(
                next_phase=Phase.VERIFY, summary="没有待修复的失败项", progress=False
            )

        primary = failures[0]
        count = state.error_signatures.get(primary.signature, 1)
        action = self.escalator.action_for(count)
        if action == "ask_human":
            self.ctx.emit(
                EventKind.STRATEGY_SWITCH,
                state,
                {"signature": primary.signature, "action": action, "attempts": count},
            )
            return PhaseOutcome(
                next_phase=Phase.BLOCKED,
                summary=f"同一错误已出现 {count} 次，自动修复无效，需要人工介入：{primary.name}",
                progress=False,
            )

        state.fix_round += 1
        step = self.ctx.begin_step(state)

        # 1) 根因分析（只读）
        debug_brief = (
            f"## 失败项\n\n"
            f"- 名称：{primary.name}\n- 命令：{primary.command}\n"
            f"- 退出码：{primary.exit_code}\n- 签名：{primary.signature}\n"
            f"- 输出尾部：\n```\n{primary.output_tail}\n```\n\n"
            f"## 历史尝试\n\n"
            f"- 该签名累计出现：{count} 次\n- 建议策略：{action}\n"
            f"- 已进行修复轮次：{state.fix_round}/{state.budget.max_fix_rounds}\n\n"
            f"## 任务状态\n\n{state_brief(state)}\n\n"
            f"## 仓库地图\n\n{repo_map_for(self.ctx)}\n\n"
            "请先定位根因，不要直接给代码。"
        )
        root_cause = await self.ctx.llm.structured(
            self.ctx.roles.messages("debugger", debug_brief),
            RootCause,
            role="debugger",
            task=f"定位失败根因：{primary.name}",
            phase=self.phase,
            step=step,
        )
        self.ctx.emit(
            EventKind.DECISION,
            state,
            {
                "decision": "root_cause",
                "hypothesis": root_cause.hypothesis,
                "confidence": root_cause.confidence,
            },
        )

        # 2) 按根因出补丁
        step = self.ctx.begin_step(state)
        targets = [f for f in primary.output_tail.split() if "/" in f and "." in f][:3]
        fix_brief = (
            f"## 根因\n\n{root_cause.hypothesis}\n\n"
            f"## 证据\n\n" + "\n".join(f"- {item}" for item in root_cause.evidence) + "\n\n"
            "## 修复步骤\n\n" + "\n".join(f"- {item}" for item in root_cause.fix_plan) + "\n\n"
            f"## 失败输出\n\n```\n{primary.output_tail}\n```\n\n"
            f"## 相关文件现状\n\n{file_excerpts(self.ctx, targets or [])}\n\n"
            f"## 仓库地图\n\n{repo_map_for(self.ctx)}\n\n"
            "只修这一个问题。不要改测试文件。"
        )
        patch = await self.ctx.llm.structured(
            self.ctx.roles.messages("coder", fix_brief),
            PatchPlan,
            role="coder",
            task=f"修复：{root_cause.hypothesis[:40]}",
            phase=self.phase,
            step=step,
        )

        applied = await self._apply(patch, state, step)
        self.ctx.emit(
            EventKind.STRATEGY_SWITCH,
            state,
            {
                "signature": primary.signature,
                "action": action,
                "attempts": count,
                "applied": applied,
                "fix_round": state.fix_round,
            },
        )
        return PhaseOutcome(
            next_phase=Phase.VERIFY,
            summary=(
                f"第 {state.fix_round} 轮修复：{root_cause.hypothesis[:60]}"
                f"（改动 {len(applied)} 个文件）"
            ),
            artifacts=applied,
            progress=bool(applied),
        )

    async def is_complete(self, state: RunState) -> GuardResult:
        if state.fix_round == 0:
            return GuardResult(ok=False, reason="尚未执行任何修复")
        return GuardResult(ok=True)

    async def _apply(self, patch: PatchPlan, state: RunState, step: int) -> list[str]:
        applied: list[str] = []
        tool_ctx = self.ctx.tool_ctx()
        for item in patch.files:
            if item.content is not None:
                result = await self.ctx.tools.call(
                    "fs_write",
                    {"path": item.path, "content": item.content},
                    tool_ctx,
                    phase=self.phase,
                    step=step,
                )
                if not result.ok and "已存在" in result.summary:
                    result = await self.ctx.tools.call(
                        "fs_edit",
                        {
                            "path": item.path,
                            "edits": [
                                {
                                    "old": _read_current(self.ctx, item.path),
                                    "new": item.content,
                                }
                            ],
                        },
                        tool_ctx,
                        phase=self.phase,
                        step=step,
                    )
            else:
                result = await self.ctx.tools.call(
                    "fs_edit",
                    {
                        "path": item.path,
                        "edits": [edit.model_dump() for edit in item.edits or []],
                    },
                    tool_ctx,
                    phase=self.phase,
                    step=step,
                )
            if result.ok:
                applied.append(item.path)
            else:
                self.ctx.emit(
                    EventKind.ERROR,
                    state,
                    {"where": "fix_apply", "path": item.path, "error": result.summary},
                )
        return applied


def _read_current(ctx: RunContext, relative: str) -> str:
    """读取文件当前内容，用于"整文件替换"式的修复补丁。"""
    path = (ctx.workspace / relative).resolve()
    if not path.is_relative_to(ctx.workspace.resolve()) or not path.is_file():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")
