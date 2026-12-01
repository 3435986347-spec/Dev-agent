from __future__ import annotations

import pytest

from devagent.core.budget import (
    BudgetTracker,
    ErrorSigner,
    LoopDetector,
    StrategyEscalator,
    args_digest,
)
from devagent.core.types import Budget, RunState
from devagent.errors import BudgetExceededError


def test_error_signature_ignores_paths_lines_and_durations() -> None:
    signer = ErrorSigner()
    first = signer.signature(
        "",
        'File "/tmp/run-a/app/main.py", line 12, in f\n'
        "ModuleNotFoundError: No module named 'app'",
        1,
    )
    second = signer.signature(
        "",
        'File "/tmp/run-b/app/main.py", line 87, in g\n'
        "ModuleNotFoundError: No module named 'app'\n"
        "took 0.31s",
        1,
    )
    assert first == second
    assert "ModuleNotFoundError" in first


def test_error_signature_distinguishes_different_errors() -> None:
    signer = ErrorSigner()
    a = signer.signature("", "AssertionError: 3 != 4", 1)
    b = signer.signature("", "KeyError: 'title'", 1)
    assert a != b


def test_error_signature_prefers_error_line_over_summary() -> None:
    signer = ErrorSigner()
    sig = signer.signature("", "E   assert 1 == 2\n===== 1 failed, 2 passed =====", 1)
    assert "assert 1 == 2" in sig


def test_record_counts_same_signature() -> None:
    signer = ErrorSigner()
    state = RunState(run_id="r", requirement="x")
    assert signer.record(state, "sig-a") == 1
    assert signer.record(state, "sig-a") == 2
    assert signer.record(state, "sig-b") == 1


def test_loop_detector_flags_repetition() -> None:
    detector = LoopDetector(window=6, threshold=3)
    results = [detector.observe("fs_edit", "abc") for _ in range(3)]
    assert results == [False, False, True]


def test_loop_detector_ignores_varied_calls() -> None:
    detector = LoopDetector(window=6, threshold=3)
    results = [detector.observe("fs_edit", f"digest-{i}") for i in range(6)]
    assert not any(results)


def test_loop_detector_window_expires() -> None:
    detector = LoopDetector(window=3, threshold=3)
    detector.observe("shell", "a")
    detector.observe("shell", "b")
    detector.observe("shell", "c")
    assert detector.observe("shell", "a") is False


@pytest.mark.parametrize(
    ("count", "action"),
    [(1, "retry_with_hint"), (2, "switch_tool"), (3, "narrow_scope"), (4, "rollback"),
     (5, "rollback"), (6, "ask_human")],
)
def test_strategy_escalation(count: int, action: str) -> None:
    assert StrategyEscalator().action_for(count) == action


def test_budget_exceeded_on_steps() -> None:
    tracker = BudgetTracker(Budget(max_steps=2))
    state = RunState(run_id="r", requirement="x")
    state.step = 3
    with pytest.raises(BudgetExceededError) as exc:
        tracker.check(state)
    assert exc.value.kind == "steps"


def test_budget_exceeded_on_tokens() -> None:
    tracker = BudgetTracker(Budget(max_tokens=100))
    state = RunState(run_id="r", requirement="x")
    state.usage.prompt_tokens = 80
    state.usage.completion_tokens = 40
    with pytest.raises(BudgetExceededError) as exc:
        tracker.check(state)
    assert exc.value.kind == "tokens"


def test_args_digest_is_order_independent() -> None:
    assert args_digest({"a": 1, "b": 2}) == args_digest({"b": 2, "a": 1})
    assert args_digest({"a": 1}) != args_digest({"a": 2})
