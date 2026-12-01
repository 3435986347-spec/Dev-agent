"""端到端：mock provider + 真实文件工具，走完八个阶段。

这是 M1 的主验收用例。它验证的是**流程与持久化**，不是模型能力：
产物来自固定夹具，DoD 明确标记为未验证。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from devagent.core.bootstrap import DEFAULT_PROMPTS_DIR, create_run, resume_run
from devagent.core.machine import StateMachine
from devagent.core.phases import build_handlers
from devagent.core.types import Budget, Phase, RunMode

REQUIREMENT = "做一个 Python 命令行计算器，支持加减乘除，带 pytest 测试"


async def _run(tmp_path: Path, *, stop_after: Phase | None = None):
    ctx, state = await create_run(
        requirement=REQUIREMENT,
        runs_root=tmp_path / "runs",
        provider_kind="mock",
        mode=RunMode.DRY_RUN,
        budget=Budget(max_steps=60),
        prompts_dir=DEFAULT_PROMPTS_DIR,
    )
    machine = StateMachine(
        ctx, build_handlers(ctx), max_phase_retries=3, stop_after=stop_after
    )
    return ctx, await machine.run(state)


async def test_full_run_reaches_done(tmp_path: Path) -> None:
    ctx, state = await _run(tmp_path)
    assert state.phase is Phase.DONE, state.last_error
    assert state.step >= 6
    assert state.usage.calls >= 5

    for artifact in ("spec.md", "design.json", "design.md", "plan.json", "verify.json",
                     "review.json", "deliverable.json", "report.md"):
        assert ctx.store.artifact_exists(artifact), f"缺少产物 {artifact}"


async def test_workspace_contains_generated_files(tmp_path: Path) -> None:
    ctx, _state = await _run(tmp_path)
    workspace = ctx.workspace
    for relative in ("calc.py", "cli.py", "tests/test_calc.py", "README.md"):
        assert (workspace / relative).is_file(), f"缺少文件 {relative}"
    # 夹具产物必须自带标记，避免被误认为模型真实产出
    assert "dry-run 固定夹具" in (workspace / "calc.py").read_text(encoding="utf-8")


async def test_dod_is_not_faked_in_dry_run(tmp_path: Path) -> None:
    ctx, state = await _run(tmp_path)
    assert state.dod["readme"] is True          # 真实文件检查
    assert state.dod["test"] is None            # 未验证，绝不能是 True
    assert state.dod["build"] is None
    report = ctx.read_artifact("report.md")
    assert "未验证" in report
    assert "未真实执行" in report


async def test_events_are_contiguous_and_replayable(tmp_path: Path) -> None:
    ctx, _state = await _run(tmp_path)
    events = list(ctx.events.iter_events())
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    kinds = {e.kind.value for e in events}
    for expected in ("run_started", "phase_entered", "llm_call", "tool_call", "run_finished"):
        assert expected in kinds

    deliverable = json.loads(ctx.read_artifact("deliverable.json"))
    assert deliverable["status"] == "done"
    assert deliverable["mode"] == "dry-run"
    assert deliverable["tasks"]


async def test_stop_after_then_resume(tmp_path: Path) -> None:
    _ctx, state = await _run(tmp_path, stop_after=Phase.IMPLEMENT)
    assert state.phase is Phase.VERIFY
    assert state.finished_at is None
    steps_before = state.step
    tokens_before = state.usage.total_tokens

    ctx2, resumed = await resume_run(
        run_id=state.run_id,
        runs_root=tmp_path / "runs",
        provider_kind="mock",
        prompts_dir=DEFAULT_PROMPTS_DIR,
    )
    final = await StateMachine(ctx2, build_handlers(ctx2)).run(resumed)
    assert final.phase is Phase.DONE
    assert final.step > steps_before
    assert final.usage.total_tokens > tokens_before

    events = list(ctx2.events.iter_events())
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    assert any(e.kind.value == "run_resumed" for e in events)


async def test_plan_has_three_tasks_with_acceptance(tmp_path: Path) -> None:
    _ctx, state = await _run(tmp_path)
    assert len(state.plan) == 3
    assert all(task.acceptance for task in state.plan)
    assert all(task.status == "done" for task in state.plan)


async def test_review_and_verify_artifacts_are_valid(tmp_path: Path) -> None:
    ctx, _ = await _run(tmp_path)
    review = json.loads(ctx.read_artifact("review.json"))
    assert review["verdict"] in {"pass", "pass_with_nits", "fail"}
    verify = json.loads(ctx.read_artifact("verify.json"))
    assert verify["failures"] == []
    assert verify["simulated"] is True


@pytest.mark.parametrize("provider", ["mock", "dryrun", "fixture"])
async def test_provider_aliases(tmp_path: Path, provider: str) -> None:
    ctx, state = await create_run(
        requirement=REQUIREMENT,
        runs_root=tmp_path / f"runs-{provider}",
        provider_kind=provider,
        mode=RunMode.DRY_RUN,
        prompts_dir=DEFAULT_PROMPTS_DIR,
    )
    final = await StateMachine(ctx, build_handlers(ctx)).run(state)
    assert final.phase is Phase.DONE
