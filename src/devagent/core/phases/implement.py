"""阶段 4：实现。一次处理一个任务，改完立即落盘并提交。

为什么不一次生成整个项目：
- 单次输出越长越容易截断、越容易前后矛盾；
- 按任务提交，失败时能精确回滚到上一个绿点；
- 每个任务的验收命令都能独立执行，问题定位快。
"""

from __future__ import annotations

from devagent.core.context import RunContext
from devagent.core.phases.common import (
    apply_patch_plan,
    file_excerpts,
    language_pitfalls,
    repo_map_for,
    state_brief,
)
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
        await self._ensure_git(state, step)
        task.status = "in_progress"
        brief = (
            f"## 当前任务\n\n"
            f"- id：{task.id}\n- 标题：{task.title}\n- 目标：{task.goal}\n"
            f"- 涉及文件：{', '.join(task.files)}\n- 验收标准：{task.acceptance}\n\n"
            f"## 规格\n\n{self.ctx.read_artifact('spec.md')}\n\n"
            f"## 设计\n\n{self.ctx.read_artifact('design.md')}\n\n"
            f"## 任务状态\n\n{state_brief(state)}\n\n"
            f"## 相关文件现状\n\n{file_excerpts(self.ctx, task.files)}\n\n"
            f"{language_pitfalls(self.ctx)}"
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
            max_tokens=20000,
        )

        ok, applied, errors = await apply_patch_plan(
            self.ctx, plan, state, phase=self.phase
        )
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
        if not applied:
            self.ctx.emit(
                EventKind.DECISION,
                state,
                {"decision": "task_no_change", "task": task.id, "notes": plan.notes[:200]},
            )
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

    async def _ensure_git(self, state: RunState, step: int) -> None:
        """第一次实现前初始化仓库：没有 git，后面的"小步提交"和回滚都无从谈起。"""
        if (self.ctx.workspace / ".git").exists():
            return
        result = await self.ctx.tools.call(
            "git", {"sub": "init"}, self.ctx.tool_ctx(), phase=self.phase, step=step
        )
        if not result.ok:
            self.ctx.emit(
                EventKind.ERROR, state, {"where": "git_init", "error": result.summary}
            )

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
