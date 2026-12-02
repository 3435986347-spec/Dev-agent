"""阶段 6：修复。Debugger 出根因 → Coder 出补丁 → 复测。

关键的克制：
- 一轮只修一件事，修完立刻回 VERIFY 复测，不攒着一起改；
- 同一错误签名重复出现时记录次数，达到阈值就升级策略或转人工；
- 修不动就 blocked，不在这里无限烧预算。
"""

from __future__ import annotations

from devagent.core.budget import ErrorSigner, StrategyEscalator
from devagent.core.context import RunContext
from devagent.core.experiences import ExperienceStore, render_experiences
from devagent.core.phases.common import (
    apply_patch_plan,
    file_excerpts,
    language_pitfalls,
    repo_map_for,
    state_brief,
)
from devagent.core.phases.verify import load_failures
from devagent.core.rollback import rollback_to_green
from devagent.core.types import (
    EventKind,
    FixRecord,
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
        self.experiences = ExperienceStore()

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

        if action == "rollback":
            step = self.ctx.begin_step(state)
            result = await rollback_to_green(self.ctx, state)
            self.ctx.emit(
                EventKind.STRATEGY_SWITCH,
                state,
                {
                    "signature": primary.signature,
                    "action": action,
                    "attempts": count,
                    "ok": result.ok,
                    "target": result.target,
                    "reopened": result.reopened,
                    "summary": result.summary,
                },
            )
            if not result.ok:
                # 回滚不可用（没有 git、已经在绿点…）不能把流程卡死：
                # 退化成普通修复，并在策略提示里写明"回滚没成功"。
                self.ctx.emit(
                    EventKind.ERROR,
                    state,
                    {"where": "fix", "error": f"回滚失败，退化为普通修复：{result.summary}"},
                )
                state.strategy_note = (
                    f"本想回滚（签名出现 {count} 次）但失败：{result.summary}。"
                    "这次必须换实现思路，不要重复上一版结构。"
                )
            else:
                state.fix_round += 1
                state.last_fix = None
                state.strategy_note = (
                    f"同一失败签名已出现 {count} 次（{primary.signature[:80]}），"
                    f"已回滚到 {result.target or '基线'}。这次必须换实现思路："
                    "先用最小复现确认失败点，再改实现；不要重复上一版的结构。"
                )
                return PhaseOutcome(
                    next_phase=Phase.IMPLEMENT,
                    summary=result.summary,
                    progress=True,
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
            f"{self._experience_block(primary.signature)}"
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
            max_tokens=16000,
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
            f"{self._action_hint(action)}"
            f"{language_pitfalls(self.ctx)}"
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
            max_tokens=16000,
        )

        _ok, applied, errors = await apply_patch_plan(
            self.ctx, patch, state, phase=self.phase
        )
        for error in errors:
            self.ctx.emit(
                EventKind.ERROR, state, {"where": "fix_apply", "error": error}
            )
        state.last_fix = FixRecord(
            signature=primary.signature,
            hypothesis=root_cause.hypothesis,
            fix_plan=list(root_cause.fix_plan),
            files=applied,
        )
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

    # ------------------------------------------------------------------ #
    def _experience_block(self, signature: str) -> str:
        language = self.ctx.language.id if self.ctx.language else None
        items = self.experiences.search(signature=signature, language=language)
        return render_experiences(items)

    @staticmethod
    def _action_hint(action: str) -> str:
        hints = {
            "retry_with_hint": (
                "## 本次策略：换提示重试\n\n"
                "上一次的修法没有生效。请重新读一遍失败输出，注意你上次可能漏看的那一行。\n\n"
            ),
            "switch_tool": (
                "## 本次策略：换工具\n\n"
                "上一次用 fs_edit 的精确补丁没成功。这次优先用 `fs_apply_diff` 提交 unified diff，"
                "或直接给出完整的 `content`（整文件替换）。\n\n"
            ),
            "narrow_scope": (
                "## 本次策略：缩小范围\n\n"
                "只改**一个文件、一处逻辑**，把改动压到最小。不要顺手重构，不要动无关文件。\n\n"
            ),
        }
        return hints.get(action, "")

    async def is_complete(self, state: RunState) -> GuardResult:
        if state.fix_round == 0:
            return GuardResult(ok=False, reason="尚未执行任何修复")
        return GuardResult(ok=True)

def _read_current(ctx: RunContext, relative: str) -> str:
    """读取文件当前内容，用于"整文件替换"式的修复补丁。"""
    path = (ctx.workspace / relative).resolve()
    if not path.is_relative_to(ctx.workspace.resolve()) or not path.is_file():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")
