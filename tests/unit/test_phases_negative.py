"""失败路径：验证失败 → 修复 → 复测，以及审查不通过回退。

这些是 M5 闭环的地基，必须在 M1 就把接口跑通，不能等到接真模型时才发现
"失败根本没被传递下去"。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import BaseModel

from devagent.core.budget import BudgetTracker
from devagent.core.context import RunContext
from devagent.core.events import EventStore
from devagent.core.machine import StateMachine
from devagent.core.phases.fix import FixPhase
from devagent.core.phases.review import ReviewPhase
from devagent.core.phases.verify import VerifyPhase
from devagent.core.state import StateStore
from devagent.core.types import (
    Budget,
    Danger,
    Phase,
    PlanTask,
    RunMode,
    RunState,
    ToolCode,
    ToolResult,
)
from devagent.llm.base import LLMRequest, LLMResponse, ToolCall
from devagent.llm.fixtures import FixtureResponder
from devagent.llm.mock import MockProvider
from devagent.llm.structured import LLMClient
from devagent.roles.registry import RoleRegistry
from devagent.tools.base import BaseTool, ToolContext
from devagent.tools.dryrun import SimulatedGit
from devagent.tools.fs import FsEdit, FsList, FsRead, FsWrite
from devagent.tools.registry import ToolRegistry


class SuiteArgs(BaseModel):
    suite: str = "test"
    extra_args: str = ""


class FlakyTestRun(BaseTool):
    """前 N 次失败、之后成功，用来驱动 verify → fix → verify 的循环。"""

    name = "test_run"
    description = "可注入失败的测试运行器"
    Args = SuiteArgs
    timeout_s = 5.0
    danger = Danger.EXEC

    def __init__(self, fail_times: int = 1) -> None:
        self.fail_times = fail_times
        self.calls = 0

    async def __call__(self, args: SuiteArgs, ctx: ToolContext) -> ToolResult:
        self.calls += 1
        if args.suite == "install":
            return ToolResult(ok=True, summary="install ok", exit_code=0)
        if self.calls <= self.fail_times:
            return ToolResult(
                ok=False,
                code=ToolCode.INTERNAL,
                summary="测试失败",
                stderr="E   assert 1 == 2\n1 failed",
                exit_code=1,
            )
        return ToolResult(ok=True, summary="通过", exit_code=0)


def _ctx(tmp_path: Path, *, responder=None, test_run: BaseTool | None = None) -> RunContext:
    store = StateStore(tmp_path / "runs", "run-1")
    state = store.create("做一个计算器", mode=RunMode.DRY_RUN, budget=Budget())
    events = EventStore(store.run_dir, state.run_id)
    provider = MockProvider(responder or FixtureResponder())
    tools = ToolRegistry(
        [FsRead, FsWrite, FsEdit, FsList, test_run or FlakyTestRun(), SimulatedGit()],
        events=events,
    )
    return RunContext(
        store=store,
        events=events,
        llm=LLMClient(provider, events=events, on_usage=state.usage.add),
        tools=tools,
        roles=RoleRegistry(Path("prompts")),
        budget=BudgetTracker(state.budget),
        mode=RunMode.DRY_RUN,
    )


def _seed(ctx: RunContext, state: RunState) -> None:
    ctx.write_artifact("spec.md", "# 规格：计算器\n\n## 目标\n\n计算器\n\n## 范围\n\n- 四则\n\n"
                       "## 验收标准\n\n- pytest\n\n## 假设\n\n- 无\n")
    ctx.write_artifact(
        "design.json",
        json.dumps(
            {
                "stack": {"language": "python"},
                "modules": [
                    {"name": "core", "responsibility": "计算", "files": ["calc.py"]},
                    {"name": "cli", "responsibility": "入口", "files": ["cli.py"]},
                ],
                "interfaces": [{"kind": "python", "spec": "add(a,b)"}],
                "test_plan": [{"level": "unit", "target": "calc", "cases": ["1+1=2"]}],
                "risks": [{"risk": "无", "mitigation": "无"}],
            },
            ensure_ascii=False,
        ),
    )
    state.plan = [
        PlanTask(id="T1", title="核心", goal="写 calc.py", files=["calc.py"],
                 acceptance="pytest", deps=[]),
        PlanTask(id="T2", title="入口", goal="写 cli.py", files=["cli.py"],
                 acceptance="pytest", deps=["T1"]),
        PlanTask(id="T3", title="测试", goal="写测试", files=["tests/test_calc.py"],
                 acceptance="pytest", deps=["T1"]),
    ]
    for task in state.plan:
        task.status = "done"
    (ctx.workspace / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")


async def test_verify_routes_to_fix_when_tests_fail(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, test_run=FlakyTestRun(fail_times=99))
    state = ctx.store.load()
    _seed(ctx, state)

    outcome = await VerifyPhase(ctx).run(state)
    assert outcome.next_phase is Phase.FIX
    payload = json.loads(ctx.read_artifact("verify.json"))
    assert payload["failures"]
    assert payload["failures"][0]["name"] == "build"
    assert state.error_signatures, "失败签名应被记录"


async def test_verify_passes_after_retry(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, test_run=FlakyTestRun(fail_times=0))
    state = ctx.store.load()
    _seed(ctx, state)
    outcome = await VerifyPhase(ctx).run(state)
    assert outcome.next_phase is Phase.REVIEW


async def test_fix_analyzes_applies_and_advances_round(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    state = ctx.store.load()
    _seed(ctx, state)
    ctx.write_artifact(
        "verify.json",
        json.dumps(
            {
                "commands": ["test_run:test"],
                "failures": [
                    {
                        "name": "test",
                        "command": "test_run:test",
                        "exit_code": 1,
                        "signature": "exit=1|assert 1 == 2",
                        "output_tail": "E   assert 1 == 2",
                    }
                ],
            },
            ensure_ascii=False,
        ),
    )

    outcome = await FixPhase(ctx).run(state)
    assert outcome.next_phase is Phase.VERIFY
    assert state.fix_round == 1
    # 夹具给的是 T1 的 calc.py 补丁；文件已存在，应走 fs_edit 整文件替换分支
    content = (ctx.workspace / "calc.py").read_text(encoding="utf-8")
    assert "def mul" in content, "补丁未落到文件里"
    events = list(ctx.events.iter_events())
    assert any(e.kind.value == "strategy_switch" for e in events)
    assert any(e.kind.value == "decision" for e in events)


async def test_fix_blocks_when_signature_repeats_too_often(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    state = ctx.store.load()
    _seed(ctx, state)
    state.error_signatures["exit=1|assert 1 == 2"] = 6
    ctx.write_artifact(
        "verify.json",
        json.dumps(
            {
                "commands": ["test_run:test"],
                "failures": [
                    {
                        "name": "test",
                        "command": "test_run:test",
                        "exit_code": 1,
                        "signature": "exit=1|assert 1 == 2",
                        "output_tail": "E   assert 1 == 2",
                    }
                ],
            },
            ensure_ascii=False,
        ),
    )
    outcome = await FixPhase(ctx).run(state)
    assert outcome.next_phase is Phase.BLOCKED
    assert state.fix_round == 0


async def test_fix_refuses_after_round_limit(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    state = ctx.store.load()
    _seed(ctx, state)
    state.fix_round = state.budget.max_fix_rounds
    guard = await FixPhase(ctx).can_enter(state)
    assert not guard.ok
    assert "上限" in guard.reason


async def test_review_fail_reopens_tasks(tmp_path: Path) -> None:
    def responder(_req: LLMRequest) -> LLMResponse:
        payload = {
            "verdict": "fail",
            "summary": "删除接口没有校验存在性",
            "findings": [
                {
                    "severity": "blocker",
                    "file": "calc.py",
                    "line": 1,
                    "issue": "缺少错误处理",
                    "suggestion": "补 ValueError",
                }
            ],
        }
        return LLMResponse(
            tool_calls=[ToolCall(id="c1", name="emit_result", arguments=payload)],
            model="test",
        )

    ctx = _ctx(tmp_path, responder=responder)
    state = ctx.store.load()
    _seed(ctx, state)
    ctx.write_artifact("verify.json", json.dumps({"commands": [], "failures": []}))

    outcome = await ReviewPhase(ctx).run(state)
    assert outcome.next_phase is Phase.IMPLEMENT
    assert any(task.status == "pending" for task in state.plan)
    assert "缺少错误处理" in ctx.read_artifact("review_findings.md")


async def test_review_pass_goes_to_deliver(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    state = ctx.store.load()
    _seed(ctx, state)
    ctx.write_artifact("verify.json", json.dumps({"commands": [], "failures": []}))
    outcome = await ReviewPhase(ctx).run(state)
    assert outcome.next_phase is Phase.DELIVER


async def test_machine_blocks_after_fix_rounds_exhausted(tmp_path: Path) -> None:
    """VERIFY 反复失败时，必须靠修复轮次上限停下来，而不是无限循环烧预算。"""
    ctx = _ctx(tmp_path, test_run=FlakyTestRun(fail_times=999))
    state = ctx.store.load()
    _seed(ctx, state)
    state.phase = Phase.VERIFY

    handlers = {Phase.VERIFY: VerifyPhase(ctx), Phase.FIX: FixPhase(ctx)}
    final = await StateMachine(ctx, handlers).run(state)

    assert final.phase is Phase.BLOCKED
    assert final.fix_round == final.budget.max_fix_rounds
    assert final.step < final.budget.max_steps, "应在预算耗尽前就停下"


@pytest.mark.parametrize("rounds", [0, 1])
async def test_fix_completion_requires_a_round(tmp_path: Path, rounds: int) -> None:
    ctx = _ctx(tmp_path)
    state = ctx.store.load()
    state.fix_round = rounds
    guard = await FixPhase(ctx).is_complete(state)
    assert guard.ok is (rounds > 0)
