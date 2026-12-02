"""任务版本：口径修正后必须升版本，且旧结果默认按 v1 解释。"""

from __future__ import annotations

from pathlib import Path

from devagent.core.tasks import load_task
from devagent.eval.runner import TaskOutcome


def test_corrected_tasks_are_versioned() -> None:
    expected = {
        "go-cli-wordcount": 3,
        "rust-cli-wordcount": 2,
        "feature-in-repo-pagination": 2,
    }
    for name, version in expected.items():
        spec = load_task(Path("evals/tasks") / f"{name}.yaml")
        assert spec.version == version, f"{name} 修正过口径，应为 v{version}"


def test_default_version_is_one() -> None:
    spec = load_task(Path("evals/tasks/py-cli-calc.yaml"))
    assert spec.version == 1


def test_outcome_defaults_to_v1_for_old_results() -> None:
    assert TaskOutcome(task_id="x", status="pass").version == 1
