"""策略升级的集成测试：同一错误重复出现时，必须真的换动作。

重点验证 `rollback` 这一档——它会执行 `git reset --hard` 回到绿点。
这是"只能靠回滚解决"的场景：改动方向错了，继续打补丁只会越走越远。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from devagent.core.budget import BudgetTracker
from devagent.core.context import RunContext
from devagent.core.events import EventStore
from devagent.core.phases.fix import FixPhase
from devagent.core.state import StateStore
from devagent.core.types import (
    Budget,
    EventKind,
    Phase,
    PlanTask,
    RunMode,
    RunState,
)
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

SIGNATURE = "exit=1|assert 1 == 2"


async def _git(sandbox: LocalSandbox, command: str) -> str:
    result = await sandbox.exec(
        f"git -c user.name=T -c user.email=t@local {command}", timeout_s=30
    )
    assert result.exit_code == 0, f"{command} 失败: {result.stderr or result.stdout}"
    return result.stdout.strip()


async def _setup(tmp_path: Path) -> tuple[RunContext, RunState, LocalSandbox, str]:
    store = StateStore(tmp_path / "runs", "rollback-case")
    state = store.create("修 bug", mode=RunMode.REAL, budget=Budget())
    workspace = store.workspace

    sandbox = LocalSandbox(workspace, run_id="rollback-case", temp_root=tmp_path / "sb")
    await sandbox.start()

    # 基线（坏状态）→ 绿点（测试通过）→ 又一次错误改动
    (workspace / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    await _git(sandbox, "init -q")
    await _git(sandbox, "add -A")
    await _git(sandbox, "commit -q -m 'baseline: broken'")

    (workspace / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    await _git(sandbox, "add -A")
    await _git(sandbox, "commit -q -m 'fix: add 改为加法'")
    green = await _git(sandbox, "rev-parse HEAD")

    (workspace / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n\n\ndef broken():\n    raise RuntimeError\n",
        encoding="utf-8",
    )
    await _git(sandbox, "add -A")
    await _git(sandbox, "commit -q -m 'feat: 引入了新问题'")

    state.green_commit = green
    state.plan = [
        PlanTask(id="T1", title="修复 add", goal="g", files=["calc.py"], acceptance="pytest"),
    ]
    state.plan[0].status = "done"
    store.save(state)

    events = EventStore(store.run_dir, state.run_id)
    ctx = RunContext(
        store=store,
        events=events,
        llm=LLMClient(MockProvider(FixtureResponder()), events=events),
        tools=ToolRegistry([*FS_TOOLS, GitTool], events=events),
        roles=RoleRegistry(Path("prompts")),
        budget=BudgetTracker(state.budget),
        mode=RunMode.REAL,
        sandbox=sandbox,
        language=LanguageRegistry.load().get("python"),
    )
    return ctx, state, sandbox, green


def _verify_payload() -> str:
    return json.dumps(
        {
            "commands": ["test_run:test"],
            "failures": [
                {
                    "name": "tests/test_calc.py::test_add",
                    "command": "test_run:test",
                    "exit_code": 1,
                    "signature": SIGNATURE,
                    "output_tail": "E   assert 1 == 2",
                }
            ],
        }
    )


async def test_repeated_error_triggers_rollback_to_green(tmp_path: Path) -> None:
    ctx, state, sandbox, green = await _setup(tmp_path)
    try:
        ctx.write_artifact("verify.json", _verify_payload())
        # 同一签名已出现 4 次 → 策略升级到 rollback 档
        state.error_signatures[SIGNATURE] = 4

        outcome = await FixPhase(ctx).run(state)

        assert outcome.next_phase is Phase.IMPLEMENT
        assert "回滚" in outcome.summary
        head = (await sandbox.exec("git rev-parse HEAD")).stdout.strip()
        assert head == green, "HEAD 应回到绿点"
        assert state.plan[0].status == "pending", "回滚后任务应重开"
        content = (ctx.workspace / "calc.py").read_text(encoding="utf-8")
        assert "broken" not in content, "错误改动应被回滚掉"
    finally:
        await sandbox.stop()


async def test_rollback_emits_strategy_switch_event(tmp_path: Path) -> None:
    ctx, state, sandbox, _green = await _setup(tmp_path)
    try:
        ctx.write_artifact("verify.json", _verify_payload())
        state.error_signatures[SIGNATURE] = 4

        await FixPhase(ctx).run(state)

        events = [e for e in ctx.events.iter_events() if e.kind is EventKind.STRATEGY_SWITCH]
        assert events, "必须留下 strategy_switch 事件"
        payload = events[-1].payload
        assert payload["action"] == "rollback"
        assert payload["ok"] is True
        assert payload["reopened"] == ["T1"]
    finally:
        await sandbox.stop()


async def test_first_occurrence_uses_cheap_strategy(tmp_path: Path) -> None:
    """第 1 次出现时不该直接回滚——先换提示重试，成本最低。"""
    ctx, state, sandbox, green = await _setup(tmp_path)
    try:
        ctx.write_artifact("verify.json", _verify_payload())
        state.error_signatures[SIGNATURE] = 1

        outcome = await FixPhase(ctx).run(state)

        assert outcome.next_phase is Phase.VERIFY
        head = (await sandbox.exec("git rev-parse HEAD")).stdout.strip()
        assert head != green, "第一次不该回滚"
        events = [e for e in ctx.events.iter_events() if e.kind is EventKind.STRATEGY_SWITCH]
        assert events[-1].payload["action"] == "retry_with_hint"
    finally:
        await sandbox.stop()
