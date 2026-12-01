"""受保护路径的写入拦截与自动回滚。

背景（实测）：模型为了补测试覆盖率擅自改了 `tests/test_calc.py`，审查连判 17 轮 fail，
每轮都把任务重开一遍，最后烧到步数预算耗尽。两个问题：
1. 违规只能在审查/交付时"事后发现"，代价是几十步；
2. 审查循环没有上限。

这里锁住修法：写入时拦截、审查时自动回滚、轮次到顶后收口。
"""

from __future__ import annotations

import json
from pathlib import Path

from devagent.core.budget import BudgetTracker
from devagent.core.context import RunContext
from devagent.core.events import EventStore
from devagent.core.phases.common import apply_patch_plan
from devagent.core.state import StateStore
from devagent.core.types import Budget, Phase, RunMode
from devagent.llm.fixtures import FixtureResponder
from devagent.llm.mock import MockProvider
from devagent.llm.structured import LLMClient
from devagent.roles.registry import RoleRegistry
from devagent.roles.schemas import FilePatch, PatchPlan
from devagent.tools.fs import FS_TOOLS
from devagent.tools.registry import ToolRegistry


def _context(tmp_path: Path, *, protected: list[str]) -> tuple[RunContext, object]:
    store = StateStore(tmp_path / "runs", "protected")
    state = store.create("x", mode=RunMode.REAL, budget=Budget())
    state.protected_paths = protected
    store.save(state)
    events = EventStore(store.run_dir, state.run_id)
    ctx = RunContext(
        store=store,
        events=events,
        llm=LLMClient(MockProvider(FixtureResponder()), events=events),
        tools=ToolRegistry(list(FS_TOOLS), events=events),
        roles=RoleRegistry(Path("prompts")),
        budget=BudgetTracker(state.budget),
        mode=RunMode.REAL,
    )
    return ctx, state


async def test_apply_patch_rejects_protected_file(tmp_path: Path) -> None:
    ctx, state = _context(tmp_path, protected=["tests"])
    (ctx.workspace / "tests").mkdir(parents=True)
    (ctx.workspace / "tests" / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")

    plan = PatchPlan(
        files=[FilePatch(path="tests/test_a.py", content="def test_x(): assert False\n")]
    )
    ok, applied, errors = await apply_patch_plan(ctx, plan, state, phase=Phase.IMPLEMENT)

    assert not ok
    assert applied == []
    assert any("受保护文件" in item for item in errors)
    # 文件内容必须原样保留
    assert (ctx.workspace / "tests" / "test_a.py").read_text(encoding="utf-8") == (
        "def test_x(): pass\n"
    )


async def test_apply_patch_allows_non_protected_file(tmp_path: Path) -> None:
    ctx, state = _context(tmp_path, protected=["tests"])
    plan = PatchPlan(files=[FilePatch(path="calc.py", content="x = 1\n")])

    ok, applied, errors = await apply_patch_plan(ctx, plan, state, phase=Phase.IMPLEMENT)

    assert ok, errors
    assert applied == ["calc.py"]


async def test_apply_patch_blocks_new_file_under_protected_dir(tmp_path: Path) -> None:
    """在受保护目录下**新增**文件同样违规（只比对旧哈希是抓不到的）。"""
    ctx, state = _context(tmp_path, protected=["tests"])
    plan = PatchPlan(files=[FilePatch(path="tests/test_new.py", content="def test_y(): pass\n")])

    ok, _applied, errors = await apply_patch_plan(ctx, plan, state, phase=Phase.IMPLEMENT)

    assert not ok
    assert any("受保护文件" in item for item in errors)


def test_is_protected_matches_dir_prefix_only() -> None:
    from devagent.core.tasks import is_protected

    assert is_protected(["tests"], "tests/test_a.py")
    assert is_protected(["tests"], "tests")
    assert not is_protected(["tests"], "tests_extra/test_a.py")
    assert not is_protected(["tests"], "src/tests.py")


def test_review_is_incomplete_after_round_cap(tmp_path: Path) -> None:
    """审查轮次到顶后必须报"未完成"，否则状态机仍会转移、继续烧预算。"""
    from devagent.core.phases.review import ReviewPhase

    ctx, state = _context(tmp_path, protected=[])
    report = {
        "verdict": "fail",
        "summary": "仍有 blocker",
        "findings": [{"severity": "blocker", "file": "a.py", "issue": "没实现"}],
    }
    ctx.write_artifact("review.json", json.dumps(report))

    phase = ReviewPhase(ctx)
    state.review_rounds = phase.MAX_REVIEW_ROUNDS + 1

    import asyncio

    guard = asyncio.run(phase.is_complete(state))
    assert not guard.ok
    assert "连续" in guard.reason


def test_review_brief_states_protected_check_as_fact(tmp_path: Path) -> None:
    """审查器必须拿到"受保护文件是否被改"的确定结论。

    实测：把"计划涉及的文件"当变更喂给审查器，它连续 7 轮判"tests 被改动"，
    而实际 diff 为空、基线里本来就有那个用例。这类判断不该交给模型推断。
    """
    from devagent.core.phases.review import ReviewPhase
    from devagent.core.tasks import hash_protected

    ctx, state = _context(tmp_path, protected=["tests"])
    (ctx.workspace / "tests").mkdir(parents=True, exist_ok=True)
    (ctx.workspace / "tests" / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
    state.protected_hashes = hash_protected(ctx.workspace, ["tests"])

    text = ReviewPhase(ctx)._protected_status(state)
    assert "**通过**" in text
    assert "不要把这一项再报为问题" in text

    (ctx.workspace / "tests" / "test_a.py").write_text("def test_x(): assert 0\n", encoding="utf-8")
    text = ReviewPhase(ctx)._protected_status(state)
    assert "**不通过**" in text
    assert "tests/test_a.py" in text
