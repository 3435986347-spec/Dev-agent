from __future__ import annotations

from pathlib import Path

import pytest

from devagent.core.budget import BudgetTracker
from devagent.core.context import RunContext
from devagent.core.events import EventStore
from devagent.core.machine import StateMachine
from devagent.core.state import StateStore
from devagent.core.types import (
    Budget,
    EventKind,
    GuardResult,
    Phase,
    PhaseOutcome,
    RunMode,
    RunState,
)
from devagent.llm.mock import MockProvider, text_response
from devagent.llm.structured import LLMClient
from devagent.roles.registry import RoleRegistry
from devagent.tools.registry import ToolRegistry


class FakeHandler:
    """可控的阶段处理器：按脚本返回 outcome，并按 complete 序列判定完成。"""

    def __init__(
        self,
        phase: Phase,
        *,
        next_phase: Phase,
        completes: list[bool] | None = None,
        progress: list[bool] | None = None,
        enter_ok: bool = True,
        raises: Exception | None = None,
    ) -> None:
        self.phase = phase
        self._next = next_phase
        self._completes = completes or [True]
        self._progress = progress or [True]
        self._enter_ok = enter_ok
        self._raises = raises
        self.calls = 0

    async def can_enter(self, state: RunState) -> GuardResult:
        return GuardResult(ok=self._enter_ok, reason="" if self._enter_ok else "守卫拒绝")

    async def run(self, state: RunState) -> PhaseOutcome:
        self.calls += 1
        if self._raises is not None:
            raise self._raises
        index = min(self.calls - 1, len(self._progress) - 1)
        return PhaseOutcome(
            next_phase=self._next,
            summary=f"{self.phase.value} 第 {self.calls} 次",
            progress=self._progress[index],
        )

    async def is_complete(self, state: RunState) -> GuardResult:
        index = min(self.calls - 1, len(self._completes) - 1)
        ok = self._completes[index]
        return GuardResult(ok=ok, reason="" if ok else "尚未完成")


def _context(tmp_path: Path, *, budget: Budget | None = None) -> RunContext:
    store = StateStore(tmp_path / "runs", "run-1")
    state = store.create("x", mode=RunMode.DRY_RUN, budget=budget or Budget())
    events = EventStore(store.run_dir, state.run_id)
    return RunContext(
        store=store,
        events=events,
        llm=LLMClient(MockProvider(lambda _req: text_response("{}")), events=events),
        tools=ToolRegistry([]),
        roles=RoleRegistry(Path("prompts")),
        budget=BudgetTracker(state.budget),
        mode=RunMode.DRY_RUN,
    )


async def test_happy_path_walks_all_phases(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    state = ctx.store.load()
    handlers = {
        Phase.CLARIFY: FakeHandler(Phase.CLARIFY, next_phase=Phase.DESIGN),
        Phase.DESIGN: FakeHandler(Phase.DESIGN, next_phase=Phase.PLAN),
        Phase.PLAN: FakeHandler(Phase.PLAN, next_phase=Phase.IMPLEMENT),
        Phase.IMPLEMENT: FakeHandler(Phase.IMPLEMENT, next_phase=Phase.VERIFY),
        Phase.VERIFY: FakeHandler(Phase.VERIFY, next_phase=Phase.REVIEW),
        Phase.REVIEW: FakeHandler(Phase.REVIEW, next_phase=Phase.DELIVER),
        Phase.DELIVER: FakeHandler(Phase.DELIVER, next_phase=Phase.DONE),
    }
    result = await StateMachine(ctx, handlers).run(state)
    assert result.phase is Phase.DONE
    entered = [e for e in ctx.events.iter_events() if e.kind is EventKind.PHASE_ENTERED]
    assert len(entered) == 7
    assert result.finished_at is not None


async def test_progress_without_completion_does_not_count_as_failure(tmp_path: Path) -> None:
    """implement 阶段每个任务只推进一步：不能因为"还没全做完"被判定为连续失败。"""
    ctx = _context(tmp_path)
    state = ctx.store.load()
    implement = FakeHandler(
        Phase.IMPLEMENT,
        next_phase=Phase.VERIFY,
        completes=[False, False, False, True],
        progress=[True, True, True, True],
    )
    handlers = {
        Phase.CLARIFY: FakeHandler(Phase.CLARIFY, next_phase=Phase.DESIGN),
        Phase.DESIGN: FakeHandler(Phase.DESIGN, next_phase=Phase.PLAN),
        Phase.PLAN: FakeHandler(Phase.PLAN, next_phase=Phase.IMPLEMENT),
        Phase.IMPLEMENT: implement,
        Phase.VERIFY: FakeHandler(Phase.VERIFY, next_phase=Phase.REVIEW),
        Phase.REVIEW: FakeHandler(Phase.REVIEW, next_phase=Phase.DELIVER),
        Phase.DELIVER: FakeHandler(Phase.DELIVER, next_phase=Phase.DONE),
    }
    result = await StateMachine(ctx, handlers).run(state)
    assert implement.calls == 4
    assert result.phase is Phase.DONE
    assert result.failure_streak == 0


async def test_repeated_failures_lead_to_blocked(tmp_path: Path) -> None:
    ctx = _context(tmp_path, budget=Budget(max_consecutive_failures=3))
    state = ctx.store.load()
    stuck = FakeHandler(
        Phase.CLARIFY,
        next_phase=Phase.DESIGN,
        completes=[False],
        progress=[False],
    )
    handlers = {Phase.CLARIFY: stuck}
    result = await StateMachine(ctx, handlers, max_phase_retries=10).run(state)
    assert result.phase is Phase.BLOCKED
    assert stuck.calls == 3
    assert result.finished_at is not None


async def test_phase_retry_limit_blocks(tmp_path: Path) -> None:
    ctx = _context(tmp_path, budget=Budget(max_consecutive_failures=99))
    state = ctx.store.load()
    stuck = FakeHandler(Phase.CLARIFY, next_phase=Phase.DESIGN, completes=[False], progress=[False])
    result = await StateMachine(ctx, {Phase.CLARIFY: stuck}, max_phase_retries=2).run(state)
    assert result.phase is Phase.BLOCKED
    assert stuck.calls == 3


async def test_guard_failure_blocks_immediately(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    state = ctx.store.load()
    handler = FakeHandler(Phase.CLARIFY, next_phase=Phase.DESIGN, enter_ok=False)
    result = await StateMachine(ctx, {Phase.CLARIFY: handler}).run(state)
    assert result.phase is Phase.BLOCKED
    assert "守卫拒绝" in (result.last_error or "")


async def test_illegal_transition_fails(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    state = ctx.store.load()
    handler = FakeHandler(Phase.CLARIFY, next_phase=Phase.DELIVER)
    result = await StateMachine(ctx, {Phase.CLARIFY: handler}).run(state)
    assert result.phase is Phase.FAILED
    assert "非法转移" in (result.last_error or "")


async def test_unexpected_exception_fails_fast(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    state = ctx.store.load()
    handler = FakeHandler(Phase.CLARIFY, next_phase=Phase.DESIGN, raises=RuntimeError("炸了"))
    result = await StateMachine(ctx, {Phase.CLARIFY: handler}).run(state)
    assert result.phase is Phase.FAILED
    assert "RuntimeError" in (result.last_error or "")


async def test_stop_after_leaves_resumable_state(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    state = ctx.store.load()
    handlers = {
        Phase.CLARIFY: FakeHandler(Phase.CLARIFY, next_phase=Phase.DESIGN),
        Phase.DESIGN: FakeHandler(Phase.DESIGN, next_phase=Phase.PLAN),
    }
    result = await StateMachine(ctx, handlers, stop_after=Phase.DESIGN).run(state)
    assert result.phase is Phase.PLAN
    assert result.finished_at is None
    assert not result.is_terminal


async def test_budget_exceeded_fails(tmp_path: Path) -> None:
    ctx = _context(tmp_path, budget=Budget(max_steps=1))
    state = ctx.store.load()

    class Stepper(FakeHandler):
        async def run(self, inner_state: RunState) -> PhaseOutcome:
            inner_state.step += 1  # 模拟 begin_step 累加
            return await super().run(inner_state)

    handler = Stepper(Phase.CLARIFY, next_phase=Phase.DESIGN, completes=[False], progress=[True])
    result = await StateMachine(ctx, {Phase.CLARIFY: handler}).run(state)
    assert result.phase is Phase.FAILED
    assert "预算" in (result.last_error or "")


async def test_events_seq_contiguous_after_run(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    state = ctx.store.load()
    handlers = {
        Phase.CLARIFY: FakeHandler(Phase.CLARIFY, next_phase=Phase.DESIGN),
        Phase.DESIGN: FakeHandler(Phase.DESIGN, next_phase=Phase.PLAN),
        Phase.PLAN: FakeHandler(Phase.PLAN, next_phase=Phase.IMPLEMENT),
        Phase.IMPLEMENT: FakeHandler(Phase.IMPLEMENT, next_phase=Phase.VERIFY),
        Phase.VERIFY: FakeHandler(Phase.VERIFY, next_phase=Phase.REVIEW),
        Phase.REVIEW: FakeHandler(Phase.REVIEW, next_phase=Phase.DELIVER),
        Phase.DELIVER: FakeHandler(Phase.DELIVER, next_phase=Phase.DONE),
    }
    await StateMachine(ctx, handlers).run(state)
    events = list(ctx.events.iter_events())
    assert [e.seq for e in events] == list(range(1, len(events) + 1))


@pytest.mark.parametrize("phase", [Phase.DONE, Phase.FAILED, Phase.BLOCKED])
async def test_terminal_states_exit_immediately(tmp_path: Path, phase: Phase) -> None:
    ctx = _context(tmp_path)
    state = ctx.store.load()
    state.phase = phase
    result = await StateMachine(ctx, {}).run(state)
    assert result.phase is phase
