"""任务版本：口径修正后必须升版本，且旧结果默认按 v1 解释。"""

from __future__ import annotations

from pathlib import Path

from devagent.core.tasks import load_task
from devagent.eval.runner import TaskOutcome


def test_corrected_tasks_are_versioned() -> None:
    for name in ("go-cli-wordcount", "rust-cli-wordcount"):
        spec = load_task(Path("evals/tasks") / f"{name}.yaml")
        assert spec.version == 2, f"{name} 修正过验收口径，必须升到 v2"


def test_default_version_is_one() -> None:
    spec = load_task(Path("evals/tasks/py-cli-calc.yaml"))
    assert spec.version == 1


def test_outcome_defaults_to_v1_for_old_results() -> None:
    assert TaskOutcome(task_id="x", status="pass").version == 1
