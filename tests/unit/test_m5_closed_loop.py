"""M5 闭环的单元测试：任务文件、经验沉淀、绿点回滚、测试完整性闸门。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from devagent.core.experiences import Experience, ExperienceStore, render_experiences
from devagent.core.rollback import rollback_to_green
from devagent.core.tasks import TaskSpec, hash_protected, load_task
from devagent.errors import ConfigError


# --------------------------------------------------------------------------- #
# 任务文件
# --------------------------------------------------------------------------- #
def test_load_bugfix_task() -> None:
    spec = load_task(Path("evals/tasks/bugfix-py-broken.yaml"))
    assert spec.id == "bugfix-py-broken"
    assert spec.language == "python"
    assert "tests/test_calc.py" in spec.workspace
    assert spec.min_failures_before >= 2
    assert spec.test_command


def test_load_missing_task_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="不存在"):
        load_task(tmp_path / "nope.yaml")


def test_load_broken_task_raises(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("id: x\nrequirement: 1\nworkspace: [oops\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_task(path)


def test_task_defaults() -> None:
    spec = TaskSpec(id="x", requirement="r")
    assert spec.workspace == {}
    assert spec.test_command is None
    assert spec.min_failures_before == 0


# --------------------------------------------------------------------------- #
# 受保护路径哈希
# --------------------------------------------------------------------------- #
def test_hash_protected_expands_directories(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
    (tmp_path / "calc.py").write_text("x = 1\n", encoding="utf-8")

    hashes = hash_protected(tmp_path, ["tests"])
    assert list(hashes) == ["tests/test_a.py"]
    assert hashes["tests/test_a.py"] == hashlib.sha256(
        b"def test_x(): pass\n"
    ).hexdigest()


def test_hash_protected_empty_when_paths_missing(tmp_path: Path) -> None:
    (tmp_path / "calc.py").write_text("x = 1\n", encoding="utf-8")
    assert hash_protected(tmp_path, ["tests"]) == {}


def test_task_protects_seeded_tests_by_default(tmp_path: Path) -> None:
    """任务没显式声明时，预置文件里的测试自动成为受保护路径。"""
    path = tmp_path / "task.yaml"
    path.write_text(
        "id: x\n"
        "requirement: y\n"
        "workspace:\n"
        "  src/a.py: 'x = 1'\n"
        "  tests/test_a.py: 'def test_x(): pass'\n",
        encoding="utf-8",
    )
    assert load_task(path).protected_paths == ["tests/test_a.py"]


def test_bugfix_task_declares_protected_paths() -> None:
    """bugfix 任务显式声明整个 tests/ 目录受保护。"""
    spec = load_task(Path("evals/tasks/bugfix-py-broken.yaml"))
    assert spec.protected_paths == ["tests"]


def test_task_protected_paths_can_be_declared_explicitly(tmp_path: Path) -> None:
    path = tmp_path / "task.yaml"
    path.write_text(
        "id: x\nrequirement: y\nexpect:\n  protected_paths: ['tests', 'api.py']\n",
        encoding="utf-8",
    )
    assert load_task(path).protected_paths == ["tests", "api.py"]


# --------------------------------------------------------------------------- #
# 经验沉淀
# --------------------------------------------------------------------------- #
def _experience(signature: str = "sig", language: str | None = "python") -> Experience:
    return Experience(
        id=Experience.make_id(signature, "run-1"),
        signature=signature,
        language=language,
        root_cause="pytest 缺 pythonpath",
        fix="在 pyproject 里加 pythonpath = [\".\"]",
        verified_by="test_run:test exit=0",
        run_id="run-1",
    )


def test_experience_roundtrip(tmp_path: Path) -> None:
    store = ExperienceStore(tmp_path / "exp.jsonl")
    store.append(_experience())
    items = store.all()
    assert len(items) == 1
    assert items[0].verified_by == "test_run:test exit=0"


def test_experience_search_prefers_same_signature(tmp_path: Path) -> None:
    store = ExperienceStore(tmp_path / "exp.jsonl")
    store.append(_experience("sig-a"))
    store.append(_experience("sig-b"))
    assert [item.signature for item in store.search(signature="sig-a")] == ["sig-a"]


def test_experience_search_falls_back_to_language(tmp_path: Path) -> None:
    store = ExperienceStore(tmp_path / "exp.jsonl")
    store.append(_experience("other-sig", language="python"))
    found = store.search(signature="brand-new", language="python")
    assert len(found) == 1


def test_experience_search_empty_when_nothing_matches(tmp_path: Path) -> None:
    store = ExperienceStore(tmp_path / "exp.jsonl")
    assert store.search(signature="x", language="rust") == []


def test_broken_experience_line_is_skipped(tmp_path: Path) -> None:
    path = tmp_path / "exp.jsonl"
    path.write_text('{"broken": \n', encoding="utf-8")
    store = ExperienceStore(path)
    store.append(_experience())
    assert len(store.all()) == 1


def test_render_experiences() -> None:
    assert render_experiences([]) == ""
    text = render_experiences([_experience()])
    assert "历史经验" in text
    assert "pytest 缺 pythonpath" in text
    assert "test_run:test exit=0" in text


# --------------------------------------------------------------------------- #
# 回滚
# --------------------------------------------------------------------------- #
class _FakeSandbox:
    """只回放固定输出的假沙箱，避免测试里真跑 git。"""

    def __init__(self, responses: dict[str, tuple[int, str]]) -> None:
        self.responses = responses
        self.commands: list[str] = []

    async def exec(self, cmd, **_kwargs):  # type: ignore[no-untyped-def]
        self.commands.append(cmd)
        code, out = self.responses.get(cmd, (0, ""))

        class _Result:
            exit_code = code
            stdout = out
            stderr = ""

        return _Result()


class _FakeCtx:
    def __init__(self, workspace: Path, sandbox: object) -> None:
        self.workspace = workspace
        self.sandbox = sandbox


async def test_rollback_without_git_returns_error(tmp_path: Path) -> None:
    ctx = _FakeCtx(tmp_path, _FakeSandbox({}))
    from devagent.core.types import RunState

    result = await rollback_to_green(ctx, RunState(run_id="r", requirement="x"))  # type: ignore[arg-type]
    assert not result.ok
    assert "不是 git 仓库" in result.summary


async def test_rollback_resets_to_green_and_reopens_tasks(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    green = "g" * 40
    head = "h" * 40
    sandbox = _FakeSandbox(
        {
            "git rev-parse HEAD": (0, head),
            f"git reset --hard {green}": (0, "HEAD is now at g"),
        }
    )
    from devagent.core.types import PlanTask, RunState

    state = RunState(run_id="r", requirement="x")
    state.green_commit = green
    state.plan = [
        PlanTask(id="T1", title="a", goal="g", files=["a.py"], acceptance="x", status="done"),
        PlanTask(id="T2", title="b", goal="g", files=["b.py"], acceptance="x", status="pending"),
    ]

    result = await rollback_to_green(_FakeCtx(tmp_path, sandbox), state)  # type: ignore[arg-type]

    assert result.ok
    assert result.target == green
    assert result.reopened == ["T1"]
    assert state.plan[0].status == "pending"
    assert state.plan[1].status == "pending"
    assert f"git reset --hard {green}" in sandbox.commands


async def test_rollback_noop_when_already_on_green(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    same = "s" * 40
    sandbox = _FakeSandbox({"git rev-parse HEAD": (0, same)})
    from devagent.core.types import RunState

    state = RunState(run_id="r", requirement="x")
    state.green_commit = same
    result = await rollback_to_green(_FakeCtx(tmp_path, sandbox), state)  # type: ignore[arg-type]
    assert not result.ok
    assert "已经在绿点" in result.summary


# --------------------------------------------------------------------------- #
# 交付前的测试完整性闸门
# --------------------------------------------------------------------------- #
def _deliver_ctx(tmp_path: Path, *, protected_hashes: dict[str, str]):
    from devagent.core.budget import BudgetTracker
    from devagent.core.context import RunContext
    from devagent.core.events import EventStore
    from devagent.core.state import StateStore
    from devagent.core.types import Budget, RunMode
    from devagent.llm.fixtures import FixtureResponder
    from devagent.llm.mock import MockProvider
    from devagent.llm.structured import LLMClient
    from devagent.roles.registry import RoleRegistry
    from devagent.tools.fs import FS_TOOLS
    from devagent.tools.registry import ToolRegistry

    store = StateStore(tmp_path / "runs", "deliver-guard")
    state = store.create("x", mode=RunMode.REAL, budget=Budget())
    state.protected_hashes = protected_hashes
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


async def test_deliver_blocks_when_tests_modified(tmp_path: Path) -> None:
    from devagent.core.phases.deliver import DeliverPhase

    ctx, state = _deliver_ctx(tmp_path, protected_hashes={"tests/test_a.py": "deadbeef"})
    (ctx.workspace / "tests").mkdir(parents=True, exist_ok=True)
    (ctx.workspace / "tests" / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
    ctx.write_artifact(
        "review.json", json.dumps({"verdict": "pass", "summary": "ok", "findings": []})
    )

    guard = await DeliverPhase(ctx).can_enter(state)

    assert not guard.ok
    assert "受保护文件被修改" in guard.reason
    assert "tests/test_a.py" in guard.reason


async def test_deliver_allows_when_tests_untouched(tmp_path: Path) -> None:
    from devagent.core.phases.deliver import DeliverPhase

    ctx, state = _deliver_ctx(tmp_path, protected_hashes={})
    (ctx.workspace / "tests").mkdir(parents=True, exist_ok=True)
    (ctx.workspace / "tests" / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
    state.protected_hashes = hash_protected(ctx.workspace, ["tests"])
    ctx.write_artifact(
        "review.json", json.dumps({"verdict": "pass", "summary": "ok", "findings": []})
    )

    guard = await DeliverPhase(ctx).can_enter(state)

    assert guard.ok, guard.reason


async def test_deliver_blocks_when_review_failed(tmp_path: Path) -> None:
    from devagent.core.phases.deliver import DeliverPhase

    ctx, state = _deliver_ctx(tmp_path, protected_hashes={})
    ctx.write_artifact(
        "review.json",
        json.dumps(
            {
                "verdict": "fail",
                "summary": "缺错误处理",
                "findings": [{"severity": "blocker", "issue": "x", "suggestion": "y"}],
            }
        ),
    )

    guard = await DeliverPhase(ctx).can_enter(state)

    assert not guard.ok
    assert "审查未通过" in guard.reason


# --------------------------------------------------------------------------- #
# 经验淘汰
# --------------------------------------------------------------------------- #
def test_prune_keeps_newest_per_signature(tmp_path: Path) -> None:
    store = ExperienceStore(tmp_path / "exp.jsonl")
    for index in range(4):
        item = _experience("same-sig")
        item.id = f"id-{index}"
        item.fix = f"修法 {index}"
        store.append(item)

    kept, dropped = store.prune(max_entries=100, max_per_signature=2)

    assert (kept, dropped) == (2, 2)
    fixes = [item.fix for item in store.all()]
    assert fixes == ["修法 2", "修法 3"], "应保留最新的两条"


def test_prune_caps_total_entries(tmp_path: Path) -> None:
    store = ExperienceStore(tmp_path / "exp.jsonl")
    for index in range(5):
        item = _experience(f"sig-{index}")
        item.id = f"id-{index}"
        store.append(item)

    kept, dropped = store.prune(max_entries=3, max_per_signature=2)

    assert (kept, dropped) == (3, 2)


def test_prune_on_empty_store_is_noop(tmp_path: Path) -> None:
    store = ExperienceStore(tmp_path / "exp.jsonl")
    assert store.prune() == (0, 0)
    assert not store.path.exists()
