"""阶段 3：规划。把设计拆成任务 DAG，并校验无环。"""

from __future__ import annotations

from devagent.core.context import RunContext
from devagent.core.phases.common import render_plan_md, validate_dag
from devagent.core.types import (
    EventKind,
    GuardResult,
    Phase,
    PhaseOutcome,
    PlanTask,
    RunState,
)
from devagent.roles.schemas import PlanDoc


class PlanPhase:
    phase = Phase.PLAN

    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx

    async def can_enter(self, state: RunState) -> GuardResult:
        if not self.ctx.store.artifact_exists("design.json"):
            return GuardResult(ok=False, reason="缺少 design.json，无法规划")
        return GuardResult(ok=True)

    async def run(self, state: RunState) -> PhaseOutcome:
        step = self.ctx.begin_step(state)
        brief = (
            f"## 规格\n\n{self.ctx.read_artifact('spec.md')}\n\n"
            f"## 设计\n\n{self.ctx.read_artifact('design.md')}\n\n"
            "请拆成 3-6 个可独立验收的任务。第一个任务要让项目尽早能跑起来，"
            "最后一个任务补 README 与启动说明。每个任务的 acceptance 必须是可执行命令。"
        )
        messages = self.ctx.roles.messages("planner", brief)
        plan = await self.ctx.llm.structured(
            messages,
            PlanDoc,
            role="planner",
            task="任务拆解",
            phase=self.phase,
            step=step,
        )

        tasks = [
            PlanTask(
                id=item.id,
                title=item.title,
                goal=item.goal,
                files=item.files,
                acceptance=item.acceptance,
                deps=item.deps,
            )
            for item in plan.tasks
        ]
        error = validate_dag(tasks)
        if error:
            self.ctx.emit(EventKind.ERROR, state, {"where": "plan", "error": error})
            return PhaseOutcome(
                next_phase=Phase.PLAN,
                summary=f"计划不合法: {error}",
                progress=False,
            )

        state.plan = tasks
        self.ctx.write_artifact("plan.json", plan.model_dump_json(indent=2))
        self.ctx.write_artifact("plan.md", render_plan_md(plan))
        self.ctx.emit(
            EventKind.DECISION,
            state,
            {"decision": "plan_ready", "tasks": [t.id for t in tasks]},
        )
        return PhaseOutcome(
            next_phase=Phase.IMPLEMENT,
            summary=f"计划完成：{len(tasks)} 个任务",
            artifacts=["plan.json", "plan.md"],
        )

    async def is_complete(self, state: RunState) -> GuardResult:
        if len(state.plan) < 3:
            return GuardResult(
                ok=False,
                reason=f"任务数 {len(state.plan)} 少于 3 个",
                hint="至少拆成 3 个可验收任务",
            )
        error = validate_dag(state.plan)
        if error:
            return GuardResult(ok=False, reason=error)
        for task in state.plan:
            if not task.acceptance.strip():
                return GuardResult(ok=False, reason=f"{task.id} 缺少验收标准")
        return GuardResult(ok=True)
