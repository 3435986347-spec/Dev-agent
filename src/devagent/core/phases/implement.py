"""阶段 4：实现。一次处理一个任务，改完立即落盘并提交。

为什么不一次生成整个项目：
- 单次输出越长越容易截断、越容易前后矛盾；
- 按任务提交，失败时能精确回滚到上一个绿点；
- 每个任务的验收命令都能独立执行，问题定位快。
"""

from __future__ import annotations

from devagent.core.context import RunContext
from devagent.core.phases.common import file_excerpts, repo_map_for, state_brief
from devagent.core.types import (
    EventKind,
    GuardResult,
    Phase,
    PhaseOutcome,
    PlanTask,
    RunState,
)
from devagent.roles.schemas import PatchPlan


class ImplementPhase:
    phase = Phase.IMPLEMENT

    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx

    async def can_enter(self, state: RunState) -> GuardResult:
        if not state.plan:
            return GuardResult(ok=False, reason="没有任务计划，无法实现")
        return GuardResult(ok=True)

    async def run(self, state: RunState) -> PhaseOutcome:
        pending = state.pending_tasks()
        if not pending:
            return PhaseOutcome(
                next_phase=Phase.VERIFY,
                summary="全部任务已完成，进入验证",
                progress=True,
            )

        task = pending[0]
        step = self.ctx.begin_step(state)
        task.status = "in_progress"
        brief = (
            f"## 当前任务\n\n"
            f"- id：{task.id}\n- 标题：{task.title}\n- 目标：{task.goal}\n"
            f"- 涉及文件：{', '.join(task.files)}\n- 验收标准：{task.acceptance}\n\n"
            f"## 规格\n\n{self.ctx.read_artifact('spec.md')}\n\n"
            f"## 设计\n\n{self.ctx.read_artifact('design.md')}\n\n"
            f"## 任务状态\n\n{state_brief(state)}\n\n"
            f"## 相关文件现状\n\n{file_excerpts(self.ctx, task.files)}\n\n"
            f"## 仓库地图\n\n{repo_map_for(self.ctx)}\n\n"
            "只做这一个任务，不要顺手改别的文件。"
        )
        messages = self.ctx.roles.messages("coder", brief)
        plan = await self.ctx.llm.structured(
            messages,
            PatchPlan,
            role="coder",
            task=f"实现任务 {task.id}：{task.title}",
            phase=self.phase,
            step=step,
        )

        ok, applied, errors = await self._apply(plan, state, step)
        if not ok:
            task.status = "pending"
            state.last_error = errors[0] if errors else "补丁应用失败"
            self.ctx.emit(
                EventKind.ERROR,
                state,
                {"where": "implement", "task": task.id, "errors": errors[:3]},
            )
            return PhaseOutcome(
                next_phase=Phase.IMPLEMENT,
                summary=f"{task.id} 未完成：{state.last_error}",
                progress=False,
            )

        task.status = "done"
        await self._commit(state, task, step)
        remaining = state.pending_tasks()
        self.ctx.emit(
            EventKind.DECISION,
            state,
            {
                "decision": "task_done",
                "task": task.id,
                "files": applied,
                "remaining": len(remaining),
            },
        )
        return PhaseOutcome(
            next_phase=Phase.VERIFY if not remaining else Phase.IMPLEMENT,
            summary=f"{task.id} 完成（{len(applied)} 个文件）",
            artifacts=applied,
        )

    async def is_complete(self, state: RunState) -> GuardResult:
        pending = state.pending_tasks()
        if pending:
            return GuardResult(
                ok=False,
                reason=f"还有 {len(pending)} 个任务未完成: {[t.id for t in pending]}",
            )
        return GuardResult(ok=True)

    # ------------------------------------------------------------------ #
    async def _apply(
        self, plan: PatchPlan, state: RunState, step: int
    ) -> tuple[bool, list[str], list[str]]:
        applied: list[str] = []
        errors: list[str] = []
        tool_ctx = self.ctx.tool_ctx()

        for patch in plan.files:
            if patch.content is not None:
                result = await self.ctx.tools.call(
                    "fs_write",
                    {"path": patch.path, "content": patch.content},
                    tool_ctx,
                    phase=self.phase,
                    step=step,
                )
                if not result.ok and result.code.value == "DENIED" and "已存在" in result.summary:
                    # 模型想"整文件重写"已存在的文件：拒绝并让它改用 fs_edit
                    errors.append(f"{patch.path}: 文件已存在，必须用 edits 做精确补丁")
                    continue
            else:
                result = await self.ctx.tools.call(
                    "fs_edit",
                    {
                        "path": patch.path,
                        "edits": [edit.model_dump() for edit in patch.edits or []],
                    },
                    tool_ctx,
                    phase=self.phase,
                    step=step,
                )

            if result.ok:
                applied.append(patch.path)
            else:
                errors.append(f"{patch.path}: {result.summary}")

        return (not errors and bool(applied)), applied, errors

    async def _commit(self, state: RunState, task: PlanTask, step: int) -> None:
        result = await self.ctx.tools.call(
            "git",
            {
                "sub": "commit",
                "args": ["-am", f"feat({task.id}): {task.title}"],
                "message": f"feat({task.id}): {task.title}",
            },
            self.ctx.tool_ctx(),
            phase=self.phase,
            step=step,
        )
        if not result.ok:
            self.ctx.emit(
                EventKind.ERROR,
                state,
                {"where": "git_commit", "error": result.summary},
            )
