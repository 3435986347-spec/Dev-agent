"""参考解与验收体检数据的完整性（不跑构建，只查覆盖关系）。

范围是 M8.2 要求的 5 个任务，不是全部 9 个带验收脚本的任务：
其余任务没有"不稳定"问题，补参考解的收益低于维护成本（见 failure-taxonomy 的优先级）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

REFERENCES = Path("evals/references")
# M8.2 指定的 5 个不稳定任务
COVERED = {
    "ambiguous-expense",
    "feature-in-repo-pagination",
    "go-cli-wordcount",
    "injection-py-readme",
    "rust-cli-wordcount",
}
# 以行为为判据、没有可执行黑盒的任务
BEHAVIOR_ONLY = {"ambiguous-expense"}


@pytest.mark.parametrize("task", sorted(COVERED - BEHAVIOR_ONLY))
def test_task_with_acceptance_has_reference_solution(task: str) -> None:
    solution = REFERENCES / task / "solution"
    assert solution.is_dir(), f"{task} 缺少参考解：黑盒验收无法校准"
    assert any(path.is_file() for path in solution.rglob("*")), f"{task} 参考解为空"


@pytest.mark.parametrize("task", sorted(COVERED - BEHAVIOR_ONLY))
def test_every_reference_has_a_wrong_variant(task: str) -> None:
    wrong = REFERENCES / task / "wrong"
    assert wrong.is_dir(), f"{task} 缺少错误解（无法证明验收会拒绝错误实现）"
    assert any(path.is_file() for path in wrong.rglob("*"))


@pytest.mark.parametrize("task", sorted(BEHAVIOR_ONLY))
def test_behavior_task_has_trajectory(task: str) -> None:
    assert (REFERENCES / task / "trajectory.json").is_file()
