"""阶段 3：规划。把设计拆成任务 DAG，并校验无环。"""

from __future__ import annotations

from devagent.core import constraints as constraint_store
from devagent.core.context import RunContext
from devagent.core.phases.common import render_plan_md, validate_dag
from devagent.core.tasks import is_protected
from devagent.core.types import (
    EventKind,
    GuardResult,
    Phase,
    PhaseOutcome,
    PlanTask,
    RunState,
)
from devagent.roles.schemas import PlanDoc


def _strip_protected(tasks, state):  # type: ignore[no-untyped-def]
    """把只涉及受保护路径的任务从计划里去掉。

    为什么在 plan 阶段做：M8.3 的归因里，feature 任务有 2/3 次是"计划让 T4 改 tests/"，
    然后 implement 连续 4 次被策略拦截，直到转人工。在计划层就发现冲突，比在实现层
    撞墙便宜得多。
    """
    protected = state.protected_paths or []
    if not protected:
        return tasks, []
    kept = []
    dropped: list[str] = []
    for task in tasks:
        allowed = [path for path in task.files if not is_protected(protected, path)]
        if not allowed:
            dropped.append(task.id)
            continue
        task.files = allowed
        kept.append(task)
    if dropped:
        kept_ids = {task.id for task in kept}
        for task in kept:
            task.deps = [dep for dep in task.deps if dep in kept_ids]
    return kept, dropped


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
            "最后一个任务补 README 与启动说明。每个任务的 acceptance 必须是可执行命令。\n\n"
            "## 必须先做：抽取约束清单\n\n"
            "从需求与规格里逐条抽出**约束**（不是功能），编号 C1、C2……，写进 `constraints`。\n"
            "约束 = 可以判定违反与否的句子，例如：不得改变既有公开签名、不要修改 tests/、\n"
            "输出恰好为数字、必须保留某个字段、页码从 1 开始。每条尽量引用原文。\n"
            "然后在每个任务的 `covers` 里写它负责满足哪些约束 id；**每条约束都必须有任务负责**。"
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
                covers=item.covers,
            )
            for item in plan.tasks
        ]
        extracted = [
            constraint_store.Constraint(id=item.id, text=item.text, source=item.source)
            for item in plan.constraints
        ]
        if not extracted:
            # 模型没给（或 mock provider）：从 spec 兜底，不阻塞流程
            extracted = constraint_store.fallback_from_spec(self.ctx.read_artifact("spec.md"))
            self.ctx.emit(
                EventKind.ERROR,
                state,
                {
                    "where": "plan",
                    "error": f"计划未给约束清单，已从 spec 兜底抽取 {len(extracted)} 条",
                    "recoverable": True,
                },
            )

        tasks, dropped = _strip_protected(tasks, state)
        if dropped:
            self.ctx.emit(
                EventKind.DECISION,
                state,
                {
                    "decision": "plan_repaired",
                    "dropped_tasks": dropped,
                    "reason": "这些任务只涉及受保护路径，按需求不能修改",
                },
            )
            if len(tasks) < 3:
                return PhaseOutcome(
                    next_phase=Phase.PLAN,
                    summary=(
                        f"移除只改受保护路径的任务 {dropped} 后不足 3 个任务，"
                        "请重新规划（不要安排修改受保护文件的任务）"
                    ),
                    progress=False,
                )
        error = validate_dag(tasks)
        if error:
            self.ctx.emit(EventKind.ERROR, state, {"where": "plan", "error": error})
            return PhaseOutcome(
                next_phase=Phase.PLAN,
                summary=f"计划不合法: {error}",
                progress=False,
            )

        hard, soft = constraint_store.split_hard_soft(extracted)
        if soft:
            self.ctx.emit(
                EventKind.DECISION,
                state,
                {
                    "decision": "constraints_soft_dropped",
                    "dropped": [item.id for item in soft],
                    "reason": "来源不是需求/验收，只作提示，不进入硬约束清单",
                },
            )
            extracted = hard

        # 只有"模型自己给了约束清单"时才强制覆盖检查；
        # 兜底抽取的清单没有 covers 信息，强查会让 mock/旧计划永远失败。
        conflict = (
            constraint_store.validate(tasks, extracted) if plan.constraints else None
        )
        if conflict:
            self.ctx.emit(EventKind.ERROR, state, {"where": "plan", "error": conflict})
            return PhaseOutcome(
                next_phase=Phase.PLAN,
                summary=f"计划未覆盖约束：{conflict}",
                progress=False,
            )

        state.plan = tasks
        self.ctx.write_artifact("plan.json", plan.model_dump_json(indent=2))
        self.ctx.write_artifact("plan.md", render_plan_md(plan))
        self.ctx.write_artifact(
            constraint_store.ARTIFACT_JSON,
            "[" + ",".join(item.model_dump_json() for item in extracted) + "]",
        )
        self.ctx.write_artifact(constraint_store.ARTIFACT_MD, constraint_store.render_md(extracted))
        self.ctx.emit(
            EventKind.DECISION,
            state,
            {
                "decision": "plan_ready",
                "tasks": [t.id for t in tasks],
                "constraints": [item.id for item in extracted],
            },
        )
        return PhaseOutcome(
            next_phase=Phase.IMPLEMENT,
            summary=f"计划完成：{len(tasks)} 个任务",
            artifacts=["plan.json", "plan.md", "constraints.json", "constraints.md"],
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
