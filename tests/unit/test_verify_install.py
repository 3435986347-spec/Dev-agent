"""回归：verify 必须先装依赖再构建/测试。

真实事故：Node 项目 verify 直接跑 build，`./node_modules/.bin/tsc` 不存在 → exit 127，
模型以为是代码问题，白烧 3 轮修复后 blocked。Python 因为 `uv run` 会自动 sync，
把这个问题掩盖了很久。
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from devagent.core.budget import BudgetTracker
from devagent.core.context import RunContext
from devagent.core.events import EventStore
from devagent.core.phases.verify import VerifyPhase
from devagent.core.state import StateStore
from devagent.core.types import (
    Budget,
    Danger,
    PlanTask,
    RunMode,
    RunState,
    ToolResult,
)
from devagent.lang.models import Cmd, LanguageConfig
from devagent.llm.fixtures import FixtureResponder
from devagent.llm.mock import MockProvider
from devagent.llm.structured import LLMClient
from devagent.roles.registry import RoleRegistry
from devagent.tools.base import BaseTool, ToolContext
from devagent.tools.fs import FS_TOOLS
from devagent.tools.registry import ToolRegistry


class SuiteArgs(BaseModel):
    suite: str = "test"
    extra_args: str = ""
    command: str | None = None


class RecordingTestRun(BaseTool):
    name = "test_run"
    description = "记录被调用的套件"
    Args = SuiteArgs
    timeout_s = 5.0
    danger = Danger.EXEC

    def __init__(self, *, install_ok: bool = True) -> None:
        self.suites: list[str] = []
        self.install_ok = install_ok

    async def __call__(self, args: SuiteArgs, ctx: ToolContext) -> ToolResult:
        self.suites.append(args.suite)
        if args.suite == "install" and not self.install_ok:
            return ToolResult(
                ok=False,
                summary="install 失败",
                exit_code=1,
                stderr="npm error network failure",
                data={"suite": "install", "failures": [{"name": "install", "message": "network"}]},
            )
        return ToolResult(
            ok=True,
            summary=f"{args.suite} 通过",
            data={"suite": args.suite, "failures": []},
        )


def _ctx(tmp_path: Path, runner: RecordingTestRun) -> RunContext:
    store = StateStore(tmp_path / "runs", "verify-install")
    state = store.create("x", mode=RunMode.REAL, budget=Budget())
    events = EventStore(store.run_dir, state.run_id)
    language = LanguageConfig(
        id="node-ish",
        display_name="Node-ish",
        install=Cmd(cmd="npm install"),
        build=Cmd(cmd="./node_modules/.bin/tsc --noEmit"),
        test=Cmd(cmd="npm test"),
    )
    return RunContext(
        store=store,
        events=events,
        llm=LLMClient(MockProvider(FixtureResponder()), events=events),
        tools=ToolRegistry([*FS_TOOLS, runner], events=events),
        roles=RoleRegistry(Path("prompts")),
        budget=BudgetTracker(state.budget),
        mode=RunMode.REAL,
        language=language,
    )


def _seed(ctx: RunContext, state: RunState) -> None:
    state.plan = [
        PlanTask(id="T1", title="t", goal="g", files=["a.ts"], acceptance="npm test"),
        PlanTask(id="T2", title="t2", goal="g", files=["b.ts"], acceptance="npm test", deps=["T1"]),
        PlanTask(id="T3", title="t3", goal="g", files=["c.ts"], acceptance="npm test", deps=["T1"]),
    ]
    for task in state.plan:
        task.status = "done"
    (ctx.workspace / "README.md").write_text("安装 运行 测试", encoding="utf-8")


async def test_verify_runs_install_before_build(tmp_path: Path) -> None:
    runner = RecordingTestRun()
    ctx = _ctx(tmp_path, runner)
    state = ctx.store.load()
    _seed(ctx, state)

    outcome = await VerifyPhase(ctx).run(state)

    assert runner.suites[0] == "install", "install 必须是第一个"
    # lint 是 advisory，也会跑一次，但不影响 verdict
    assert runner.suites == ["install", "build", "test", "lint"]
    assert state.deps_installed
    assert outcome.next_phase.value == "review"


async def test_verify_does_not_reinstall_on_second_pass(tmp_path: Path) -> None:
    runner = RecordingTestRun()
    ctx = _ctx(tmp_path, runner)
    state = ctx.store.load()
    _seed(ctx, state)

    await VerifyPhase(ctx).run(state)
    runner.suites.clear()
    await VerifyPhase(ctx).run(state)

    assert "install" not in runner.suites
    assert runner.suites == ["build", "test", "lint"]


async def test_install_failure_skips_build_and_test(tmp_path: Path) -> None:
    runner = RecordingTestRun(install_ok=False)
    ctx = _ctx(tmp_path, runner)
    state = ctx.store.load()
    _seed(ctx, state)

    outcome = await VerifyPhase(ctx).run(state)

    assert runner.suites == ["install"], "装不上就不该继续跑 build/test"
    assert not state.deps_installed
    assert outcome.next_phase.value == "fix"
    payload = json.loads(ctx.read_artifact("verify.json"))
    assert payload["failures"][0]["name"] == "install"
