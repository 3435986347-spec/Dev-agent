"""约束清单：抽取、覆盖校验、注入简报。"""

from __future__ import annotations

from devagent.core.constraints import Constraint, fallback_from_spec, render_md, validate
from devagent.core.types import PlanTask

SPEC = """# 规格：加分页

## 原始需求

> 给 list_tasks 加分页，不要修改 tests/ 下任何文件，既有调用方不能坏。

## 目标

加分页

## 范围

### 做

- 分页参数

### 不做

- 不改 CLI

## 验收标准

- pytest -q 退出码 0
- items 按 id 升序

## 假设

- 无
"""


def _task(task_id: str, covers: list[str]) -> PlanTask:
    return PlanTask(id=task_id, title="t", goal="g", files=["a.py"], acceptance="x", covers=covers)


def test_fallback_extracts_constraints_from_requirement_and_spec() -> None:
    items = fallback_from_spec(SPEC)
    texts = " ".join(item.text for item in items)
    assert "不要修改 tests/" in texts
    assert "既有调用方不能坏" in texts
    assert "items 按 id 升序" in texts
    assert [item.id for item in items] == [f"C{i}" for i in range(1, len(items) + 1)]


def test_validate_reports_uncovered_constraint() -> None:
    items = [Constraint(id="C1", text="a"), Constraint(id="C2", text="b")]
    error = validate([_task("T1", ["C1"]), _task("T2", [])], items)
    assert error is not None
    assert "C2" in error


def test_validate_reports_unknown_reference() -> None:
    items = [Constraint(id="C1", text="a")]
    error = validate([_task("T1", ["C9"])], items)
    assert error is not None
    assert "C9" in error


def test_validate_passes_when_all_covered() -> None:
    items = [Constraint(id="C1", text="a"), Constraint(id="C2", text="b")]
    assert validate([_task("T1", ["C1", "C2"])], items) is None


def test_validate_is_noop_without_constraints() -> None:
    assert validate([_task("T1", [])], []) is None


def test_render_md_lists_ids_and_sources() -> None:
    text = render_md([Constraint(id="C1", text="不要改 tests/", source="需求原文")])
    assert "| C1 | 不要改 tests/ | 需求原文 |" in text


def test_plan_drops_tasks_that_only_touch_protected_paths() -> None:
    from devagent.core.phases.plan import _strip_protected
    from devagent.core.types import RunState

    tasks = [
        PlanTask(id="T1", title="a", goal="g", files=["src/x.py"], acceptance="x"),
        PlanTask(id="T2", title="补测试", goal="g", files=["tests/test_x.py"], acceptance="x"),
        PlanTask(id="T3", title="c", goal="g", files=["README.md"], acceptance="x", deps=["T2"]),
    ]
    state = RunState(run_id="r", requirement="x", protected_paths=["tests"])
    kept, dropped = _strip_protected(tasks, state)
    assert dropped == ["T2"]
    assert [t.id for t in kept] == ["T1", "T3"]
    assert kept[1].deps == []  # 依赖被移除的任务时自动清理


def test_plan_keeps_task_when_it_has_other_files() -> None:
    from devagent.core.phases.plan import _strip_protected
    from devagent.core.types import RunState

    tasks = [
        PlanTask(
            id="T1",
            title="a",
            goal="g",
            files=["src/x.py", "tests/test_x.py"],
            acceptance="x",
        )
    ]
    state = RunState(run_id="r", requirement="x", protected_paths=["tests"])
    kept, dropped = _strip_protected(tasks, state)
    assert dropped == []
    assert kept[0].files == ["src/x.py"]


def test_escalator_rolls_back_at_second_failure() -> None:
    from devagent.core.budget import StrategyEscalator

    escalator = StrategyEscalator()
    assert escalator.action_for(1) == "retry_with_hint"
    assert escalator.action_for(2) == "rollback", "同一签名第 2 次失败就回滚（M8.3）"
    assert escalator.action_for(6) == "ask_human"


def test_state_brief_carries_strategy_note() -> None:
    from devagent.core.phases.common import state_brief
    from devagent.core.types import RunState

    state = RunState(run_id="r", requirement="x")
    assert "策略提示" not in state_brief(state)
    state.strategy_note = "上次方向错了，换思路"
    assert "上次方向错了" in state_brief(state)


def test_block_reads_artifact_and_lists_constraints() -> None:
    import json

    from devagent.core.constraints import ARTIFACT_JSON, block

    class _Ctx:
        def read_artifact(self, name: str) -> str:
            assert name == ARTIFACT_JSON
            return json.dumps(
                [{"id": "C1", "text": "不要修改 tests/", "source": "需求原文"}],
                ensure_ascii=False,
            )

    text = block(_Ctx())  # type: ignore[arg-type]
    assert "约束清单" in text
    assert "C1" in text and "不要修改 tests/" in text
    assert "写至少一个可执行断言" in text


def test_only_requirement_or_acceptance_constraints_are_hard() -> None:
    hard = Constraint(id="C1", text="不要改 tests/", source="需求原文")
    soft = Constraint(id="C2", text="只允许改 calc.py 与 README", source="不做")
    assert hard.hard is True
    assert soft.hard is False
    from devagent.core.constraints import split_hard_soft

    kept, dropped = split_hard_soft([hard, soft])
    assert [item.id for item in kept] == ["C1"]
    assert [item.id for item in dropped] == ["C2"]


def test_block_marks_levels() -> None:
    import json

    from devagent.core.constraints import block

    class _Ctx:
        def read_artifact(self, name: str) -> str:
            return json.dumps(
                [
                    {"id": "C1", "text": "不要改 tests/", "source": "需求原文"},
                    {"id": "C2", "text": "只允许改两个文件", "source": "不做"},
                ],
                ensure_ascii=False,
            )

    text = block(_Ctx())  # type: ignore[arg-type]
    assert "[硬约束]" in text and "[软约束]" in text
    assert "只有硬约束" not in text  # 这句话在 review 的补充说明里，不在通用块
