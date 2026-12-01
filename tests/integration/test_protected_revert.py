"""受保护文件的自动回滚（真实 git + 真实沙箱）。

场景：模型改了预置测试，审查判 fail。系统应当把受保护文件回滚到基线提交，
然后回到 verify 重跑，而不是让模型再猜一轮（实测猜了 17 轮）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from devagent.core.budget import BudgetTracker
from devagent.core.context import RunContext
from devagent.core.events import EventStore
from devagent.core.phases.review import ReviewPhase
from devagent.core.state import StateStore
from devagent.core.tasks import TaskSpec, hash_protected, seed_workspace
from devagent.core.types import Budget, RunMode
from devagent.lang.registry import LanguageRegistry
from devagent.llm.fixtures import FixtureResponder
from devagent.llm.mock import MockProvider
from devagent.llm.structured import LLMClient
from devagent.roles.registry import RoleRegistry
from devagent.sandbox.local import LocalSandbox
from devagent.tools.fs import FS_TOOLS
from devagent.tools.git import GitTool
from devagent.tools.registry import ToolRegistry

pytestmark = pytest.mark.integration

SPEC = TaskSpec(
    id="revert-test",
    requirement="修 bug",
    language="python",
    workspace={
        "calc.py": "def add(a, b):\n    return a - b\n",
        "tests/test_calc.py": (
            "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
        ),
        "README.md": "# 项目\n\n## 安装\n\n## 运行\n\n## 测试\n",
    },
    expect={"protected_paths": ["tests"]},
)


async def _context(tmp_path: Path) -> tuple[RunContext, object]:
    store = StateStore(tmp_path / "runs", "revert")
    state = store.create("x", mode=RunMode.REAL, budget=Budget())

    _, baseline = await seed_workspace(SPEC, store.workspace, run_id=state.run_id)
    state.protected_paths = SPEC.protected_paths
    state.protected_hashes = hash_protected(store.workspace, SPEC.protected_paths)
    state.baseline_commit = baseline
    store.save(state)

    sandbox = LocalSandbox(store.workspace, run_id=state.run_id)
    await sandbox.start()
    events = EventStore(store.run_dir, state.run_id)
    ctx = RunContext(
        store=store,
        events=events,
        llm=LLMClient(MockProvider(FixtureResponder()), events=events),
        tools=ToolRegistry([*FS_TOOLS, GitTool()], events=events),
        roles=RoleRegistry(Path("prompts")),
        budget=BudgetTracker(state.budget),
        mode=RunMode.REAL,
        sandbox=sandbox,
        language=LanguageRegistry.load().get("python"),
    )
    return ctx, state


async def test_revert_restores_modified_test_file(tmp_path: Path) -> None:
    ctx, state = await _context(tmp_path)
    assert state.baseline_commit
    test_file = ctx.workspace / "tests" / "test_calc.py"
    original = test_file.read_text(encoding="utf-8")

    test_file.write_text(original + "\n\ndef test_extra():\n    assert True\n", encoding="utf-8")
    assert test_file.read_text(encoding="utf-8") != original

    try:
        reverted = await ReviewPhase(ctx)._revert_protected(state)
    finally:
        await ctx.aclose()

    assert reverted == ["tests/test_calc.py"]
    assert test_file.read_text(encoding="utf-8") == original


async def test_revert_is_noop_when_nothing_changed(tmp_path: Path) -> None:
    ctx, state = await _context(tmp_path)
    try:
        assert await ReviewPhase(ctx)._revert_protected(state) == []
    finally:
        await ctx.aclose()


async def test_revert_leaves_implementation_untouched(tmp_path: Path) -> None:
    """回滚只动受保护文件，模型对实现的修复必须保留。"""
    ctx, state = await _context(tmp_path)
    calc = ctx.workspace / "calc.py"
    calc.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (ctx.workspace / "tests" / "test_calc.py").write_text(
        "def test_nothing():\n    pass\n", encoding="utf-8"
    )

    try:
        reverted = await ReviewPhase(ctx)._revert_protected(state)
    finally:
        await ctx.aclose()

    assert reverted == ["tests/test_calc.py"]
    assert "a + b" in calc.read_text(encoding="utf-8")
