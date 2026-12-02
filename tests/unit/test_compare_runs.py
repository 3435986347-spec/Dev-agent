"""修复前后对比脚本的口径：单次通过率、步数只取通过的尝试。"""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

from devagent.eval.runner import Attempt, EvalSummary, TaskOutcome

_SPEC = importlib.util.spec_from_file_location(
    "compare_runs", Path("scripts/compare_runs.py")
)
assert _SPEC and _SPEC.loader
module = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(module)


def _outcome(task_id: str, statuses: list[str]) -> TaskOutcome:
    attempts = [
        Attempt(status=status, steps=10 if status == "pass" else 30, tokens=100)
        for status in statuses
    ]
    if all(s == "pass" for s in statuses):
        status = "pass"
    elif any(s == "pass" for s in statuses):
        status = "unstable"
    else:
        status = "fail"
    return TaskOutcome(task_id=task_id, status=status, attempts=attempts)


def _summary(results: list[TaskOutcome], jobs: int = 3) -> EvalSummary:
    now = datetime.now(UTC)
    return EvalSummary(
        started_at=now,
        finished_at=now,
        provider="deepseek",
        model="deepseek-flash",
        results=results,
        jobs=jobs,
        repeat=10,
        commit="abc1234",
    )


def test_compare_shows_rate_change_and_keeps_means_of_passed_only() -> None:
    before = _summary([_outcome("t", ["pass", "fail"])])
    after = _summary([_outcome("t", ["pass", "pass"])])
    text = module.compare(before, after)
    assert "50%（1/2）" in text
    assert "100%（2/2）" in text
    assert "+50pt" in text
    assert "10 → 10" in text, "步数只取通过的尝试（失败的 30 步不应混入）"


def test_compare_reports_jobs_mismatch() -> None:
    before = _summary([_outcome("t", ["pass"])], jobs=1)
    after = _summary([_outcome("t", ["pass"])], jobs=3)
    assert before.jobs != after.jobs
    assert "| --jobs | 1 | 3 |" in module.compare(before, after)
