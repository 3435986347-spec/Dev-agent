"""状态机：阶段转移、守卫、完成校验、checkpoint。

一个阶段的一次 `run()` 可能只推进一小步（例如 implement 只做一个任务）。
所以"未达完成标准"不等于"失败"：
- `outcome.progress=True` → 清零失败计数，继续在本阶段推进；
- `progress=False` 或抛异常 → 累加连续失败，超阈值转 blocked。

这条区分是长任务能跑完的关键。没有它，一个 5 个任务的项目会在第 4 个任务
被误判成"连续失败"而中断。
"""

from __future__ import annotations

from typing import Protocol

import structlog

from devagent.core.context import RunContext
from devagent.core.report import write_final_report
from devagent.core.types import (
    EventKind,
    GuardResult,
    Phase,
    PhaseOutcome,
    RunState,
    utcnow,
)
from devagent.errors import BudgetExceededError, ProviderError, StructuredOutputError

log = structlog.get_logger(__name__)

TRANSITIONS: dict[Phase, frozenset[Phase]] = {
    Phase.CLARIFY: frozenset({Phase.DESIGN, Phase.BLOCKED, Phase.FAILED}),
    Phase.DESIGN: frozenset({Phase.PLAN, Phase.CLARIFY, Phase.BLOCKED, Phase.FAILED}),
    Phase.PLAN: frozenset({Phase.IMPLEMENT, Phase.DESIGN, Phase.BLOCKED, Phase.FAILED}),
    Phase.IMPLEMENT: frozenset({Phase.VERIFY, Phase.FIX, Phase.BLOCKED, Phase.FAILED}),
    Phase.VERIFY: frozenset({Phase.REVIEW, Phase.FIX, Phase.BLOCKED, Phase.FAILED}),
    Phase.FIX: frozenset({Phase.VERIFY, Phase.IMPLEMENT, Phase.BLOCKED, Phase.FAILED}),
    # REVIEW -> VERIFY：受保护文件被自动回滚后，必须重新跑一遍测试再复审
    Phase.REVIEW: frozenset(
        {Phase.DELIVER, Phase.IMPLEMENT, Phase.VERIFY, Phase.BLOCKED, Phase.FAILED}
    ),
    Phase.DELIVER: frozenset({Phase.DONE, Phase.FIX, Phase.BLOCKED, Phase.FAILED}),
    Phase.DONE: frozenset(),
    Phase.FAILED: frozenset(),
    Phase.BLOCKED: frozenset(),
}


class PhaseHandler(Protocol):
    phase: Phase

    async def can_enter(self, state: RunState) -> GuardResult: ...

    async def run(self, state: RunState) -> PhaseOutcome: ...

    async def is_complete(self, state: RunState) -> GuardResult: ...


class StateMachine:
    def __init__(
        self,
        ctx: RunContext,
        handlers: dict[Phase, PhaseHandler],
        *,
        max_phase_retries: int | None = None,
        stop_after: Phase | None = None,
    ) -> None:
        self.ctx = ctx
        self.handlers = handlers
        self.max_phase_retries = max_phase_retries or 3
        self.stop_after = stop_after

    # ------------------------------------------------------------------ #
    async def run(self, state: RunState) -> RunState:
        while not state.is_terminal:
            try:
                self.ctx.budget.check(state)
            except BudgetExceededError as exc:
                self._finish(state, Phase.FAILED, str(exc))
                break

            current = state.phase
            handler = self.handlers.get(current)
            if handler is None:
                self._finish(state, Phase.FAILED, f"没有 {current.value} 阶段的处理器")
                break

            guard = await handler.can_enter(state)
            if not guard.ok:
                self._finish(state, Phase.BLOCKED, guard.reason)
                break

            self.ctx.emit(EventKind.PHASE_ENTERED, state, {"phase": current.value})
            outcome: PhaseOutcome | None = None
            failure_reason = ""
            try:
                outcome = await handler.run(state)
            except BudgetExceededError as exc:
                self._finish(state, Phase.FAILED, str(exc))
                break
            except StructuredOutputError as exc:
                # 结构化输出失败 = 本阶段没有推进。这里绝不能再去查 is_complete，
                # 否则可能拿到 True 并试图 transition(current -> current)（非法转移）。
                outcome = None
                failure_reason = f"结构化输出失败: {exc}"
            except ProviderError as exc:
                self._finish(state, Phase.FAILED, f"模型调用失败: {exc}")
                break
            except Exception as exc:
                log.exception("phase_crashed", phase=current.value)
                self._finish(state, Phase.FAILED, f"{type(exc).__name__}: {exc}")
                break

            if outcome is None:
                if self._record_failure(state, current, failure_reason):
                    break
                continue

            complete = await handler.is_complete(state)
            if complete.ok:
                target = outcome.next_phase
                if target not in TRANSITIONS[current]:
                    self._finish(
                        state, Phase.FAILED, f"非法转移 {current.value} -> {target.value}"
                    )
                    break
                self.ctx.emit(
                    EventKind.PHASE_EXITED,
                    state,
                    {"phase": current.value, "to": target.value, "summary": outcome.summary},
                )
                self._transition(state, target, outcome.summary)
                state.phase_retries[current.value] = 0
                state.failure_streak = 0
                self.ctx.store.checkpoint(state)
                self.ctx.store.save(state)
                if self.stop_after is not None and current is self.stop_after:
                    self.ctx.emit(
                        EventKind.DECISION,
                        state,
                        {"decision": "stop_after", "phase": current.value},
                    )
                    return state
                continue

            # 未达完成标准
            if outcome.progress:
                state.phase_retries[current.value] = 0
                state.failure_streak = 0
                self.ctx.store.save(state)
                continue

            if self._record_failure(
                state, current, complete.reason or outcome.summary, complete.hint
            ):
                break
            continue

        if state.finished_at is None:
            self._finish(state, state.phase, state.last_error or "结束")
        return state

    # ------------------------------------------------------------------ #
    def _record_failure(
        self, state: RunState, current: Phase, reason: str, hint: str = ""
    ) -> bool:
        """记一次失败。返回 True 表示已达阈值、状态机应当停止。"""
        state.failure_streak += 1
        retries = state.phase_retries.get(current.value, 0) + 1
        state.phase_retries[current.value] = retries
        state.last_error = reason
        self.ctx.emit(
            EventKind.ERROR,
            state,
            {
                "where": f"phase:{current.value}",
                "reason": reason,
                "hint": hint,
                "failure_streak": state.failure_streak,
                "retries": retries,
            },
        )
        if (
            state.failure_streak >= state.budget.max_consecutive_failures
            or retries > self.max_phase_retries
        ):
            self._finish(
                state,
                Phase.BLOCKED,
                f"{current.value} 阶段连续失败 {state.failure_streak} 次：{reason}",
            )
            return True
        self.ctx.store.save(state)
        return False

    # ------------------------------------------------------------------ #
    def _transition(self, state: RunState, target: Phase, reason: str) -> None:
        previous = state.phase
        state.phase = target
        self.ctx.emit(
            EventKind.DECISION,
            state,
            {
                "decision": "transition",
                "from": previous.value,
                "to": target.value,
                "reason": reason,
            },
            phase=target,
        )

    def _finish(self, state: RunState, phase: Phase, reason: str) -> None:
        state.phase = phase
        state.finished_at = utcnow()
        state.last_error = reason if phase in (Phase.FAILED, Phase.BLOCKED) else state.last_error
        self.ctx.emit(
            EventKind.RUN_FINISHED,
            state,
            {
                "status": phase.value,
                "reason": reason,
                "steps": state.step,
                "tokens": state.usage.total_tokens,
                "cost_usd": round(state.usage.cost_usd, 6),
            },
        )
        self.ctx.store.checkpoint(state)
        self.ctx.store.save(state)
        # 报告属于"整次运行"，只有终态才能写出正确的 status，所以放在这里收尾
        write_final_report(self.ctx.store, state)
