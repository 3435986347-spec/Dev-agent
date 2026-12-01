"""真实工具集成测试：shell / git / test_run / search / patch / 策略。

全部在临时工作区里跑真实命令，不联网。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from devagent.core.events import EventStore
from devagent.core.types import ToolCode
from devagent.lang.registry import LanguageRegistry
from devagent.sandbox.local import LocalSandbox
from devagent.sandbox.policy import PolicyEngine
from devagent.tools.base import ToolContext
from devagent.tools.fs import FS_TOOLS
from devagent.tools.git import GitTool
from devagent.tools.patch import ApplyDiff
from devagent.tools.registry import ToolRegistry
from devagent.tools.search import SearchSymbol, SearchText
from devagent.tools.shell import ShellExec
from devagent.tools.testrunner import TestRun

pytestmark = pytest.mark.integration


@pytest.fixture
async def env(tmp_path: Path, workspace: Path):
    sandbox = LocalSandbox(workspace, run_id="tools", temp_root=tmp_path / "sb")
    await sandbox.start()
    events = EventStore(tmp_path / "run", "tools")
    registry = ToolRegistry(
        [*FS_TOOLS, ShellExec, GitTool, TestRun, SearchText, SearchSymbol, ApplyDiff],
        events=events,
        policy=PolicyEngine.load().as_hook(),
    )
    ctx = ToolContext(
        run_id="tools",
        workspace=workspace,
        sandbox=sandbox,
        language=LanguageRegistry.load().get("python"),
    )
    try:
        yield registry, ctx, workspace
    finally:
        await sandbox.stop()


async def test_shell_exec_runs_real_command(env) -> None:
    registry, ctx, workspace = env
    result = await registry.call("shell_exec", {"cmd": "echo hi > out.txt"}, ctx)
    assert result.ok
    assert (workspace / "out.txt").read_text(encoding="utf-8").strip() == "hi"


async def test_shell_exec_reports_failure(env) -> None:
    registry, ctx, _ = env
    result = await registry.call("shell_exec", {"cmd": "exit 3"}, ctx)
    assert not result.ok
    assert result.exit_code == 3


async def test_shell_timeout_is_reported(env) -> None:
    registry, ctx, _ = env
    result = await registry.call("shell_exec", {"cmd": "sleep 20", "timeout_s": 1}, ctx)
    assert result.code is ToolCode.TIMEOUT
    assert result.exit_code is not None


async def test_policy_blocks_destructive_command(env) -> None:
    registry, ctx, _ = env
    result = await registry.call("shell_exec", {"cmd": "rm -rf /tmp/x"}, ctx)
    assert result.code is ToolCode.POLICY_BLOCKED
    assert "deny-rm-recursive" in result.summary


async def test_policy_blocks_privilege_escalation(env) -> None:
    registry, ctx, _ = env
    result = await registry.call("shell_exec", {"cmd": "sudo ls"}, ctx)
    assert result.code is ToolCode.POLICY_BLOCKED


async def test_git_init_and_status(env) -> None:
    registry, ctx, workspace = env
    init = await registry.call("git", {"sub": "init"}, ctx)
    assert init.ok, init.summary
    (workspace / "a.txt").write_text("x", encoding="utf-8")
    status = await registry.call("git", {"sub": "status", "args": ["--short"]}, ctx)
    assert status.ok
    assert "a.txt" in status.stdout


async def test_git_commit_creates_history_with_new_files(env) -> None:
    """回归：`commit -am` 对未跟踪文件无效，必须能提交新建文件。"""
    registry, ctx, workspace = env
    assert (await registry.call("git", {"sub": "init"}, ctx)).ok
    (workspace / "new_file.txt").write_text("hello", encoding="utf-8")
    committed = await registry.call(
        "git", {"sub": "commit", "message": "feat: add new file"}, ctx
    )
    assert committed.ok, committed.summary
    log = await registry.call("git", {"sub": "log", "args": ["--oneline"]}, ctx)
    assert "feat: add new file" in log.stdout


async def test_git_commit_requires_message(env) -> None:
    registry, ctx, _ = env
    result = await registry.call("git", {"sub": "commit"}, ctx)
    assert result.code is ToolCode.INVALID_ARGS


async def test_git_hard_reset_is_refused(env) -> None:
    registry, ctx, _ = env
    result = await registry.call("git", {"sub": "reset", "args": ["--hard"]}, ctx)
    # 策略层先拦（ask → 非交互模式下按拒绝处理）
    assert result.code is ToolCode.POLICY_BLOCKED
    assert "ask-git-hard-reset" in result.summary


async def test_test_run_parses_pytest_failures(env) -> None:
    """只测解析逻辑：用一段自包含脚本模拟 pytest 的输出，不依赖环境里有没有 pytest。"""
    registry, ctx, _ = env
    fake = (
        "import sys; "
        "print(\"FAILED tests/test_calc.py::test_bad - assert 3 == 4\"); "
        "sys.exit(1)"
    )
    result = await registry.call(
        "test_run", {"suite": "test", "command": f"python3 -c '{fake}'"}, ctx
    )
    assert not result.ok
    failures = result.data["failures"]
    assert failures and "test_bad" in failures[0]["name"]
    assert "3 == 4" in failures[0]["message"]


async def test_test_run_passes_on_green_suite(env) -> None:
    registry, ctx, _ = env
    result = await registry.call(
        "test_run", {"suite": "test", "command": "python3 -c 'print(\"2 passed\")'"}, ctx
    )
    assert result.ok, result.summary
    assert result.data["failures"] == []


async def test_test_run_without_language_or_command_fails_clearly(env) -> None:
    registry, ctx, _ = env
    ctx.language = None
    result = await registry.call("test_run", {"suite": "test"}, ctx)
    assert result.code is ToolCode.INVALID_ARGS
    assert "command" in result.summary


async def test_search_text_finds_pattern(env) -> None:
    registry, ctx, workspace = env
    (workspace / "mod.py").write_text("def compute_total():\n    return 42\n", encoding="utf-8")
    result = await registry.call("search_text", {"pattern": "compute_total"}, ctx)
    assert result.ok
    assert result.data["count"] >= 1
    assert "mod.py" in result.stdout


async def test_search_symbol_finds_definition(env) -> None:
    registry, ctx, workspace = env
    (workspace / "mod.py").write_text(
        "class Store:\n    pass\n\n\ndef load():\n    pass\n", encoding="utf-8"
    )
    result = await registry.call("search_symbol", {"name": "store", "kind": "class"}, ctx)
    assert result.data["count"] == 1
    assert result.data["matches"][0]["name"] == "Store"


async def test_apply_diff_modifies_file(env) -> None:
    registry, ctx, workspace = env
    target = workspace / "a.py"
    target.write_text("x = 1\ny = 2\n", encoding="utf-8")
    patch = (
        "--- a/a.py\n+++ b/a.py\n@@ -1,2 +1,2 @@\n-x = 1\n+x = 10\n y = 2\n"
    )
    result = await registry.call("fs_apply_diff", {"patch_text": patch}, ctx)
    assert result.ok, result.summary
    assert target.read_text(encoding="utf-8") == "x = 10\ny = 2\n"


async def test_apply_diff_rejects_bad_context_without_writing(env) -> None:
    registry, ctx, workspace = env
    target = workspace / "a.py"
    target.write_text("x = 1\n", encoding="utf-8")
    patch = "--- a/a.py\n+++ b/a.py\n@@ -1,1 +1,1 @@\n-x = 999\n+x = 2\n"
    result = await registry.call("fs_apply_diff", {"patch_text": patch}, ctx)
    assert not result.ok
    assert target.read_text(encoding="utf-8") == "x = 1\n"


async def test_apply_diff_creates_new_file(env) -> None:
    registry, ctx, workspace = env
    patch = "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1,2 @@\n+a = 1\n+b = 2\n"
    result = await registry.call("fs_apply_diff", {"patch_text": patch}, ctx)
    assert result.ok, result.summary
    assert (workspace / "new.py").read_text(encoding="utf-8") == "a = 1\nb = 2\n"


async def test_test_run_failure_keeps_output_when_unparsable(env) -> None:
    """回归：解析不出结构化失败时，必须带上输出尾部。

    实测：`go test ./...` 失败输出是 `--- FAIL: ... / FAIL`，既没有 pytest 的
    FAILED 行也不含 "Error"，早期只回"退出码 1"，调试器在零信息下盲改两轮。
    """
    registry, ctx, _ = env
    fake = (
        "import sys; "
        "print('--- FAIL: TestCount (0.00s)'); "
        "print('    wc_test.go:25: expected 3, got 2'); "
        "print('FAIL'); "
        "sys.exit(1)"
    )
    result = await registry.call(
        "test_run", {"suite": "test", "command": f"python3 -c \"{fake}\""}, ctx
    )
    assert not result.ok
    message = result.data["failures"][0]["message"]
    assert "--- FAIL: TestCount" in message
    assert "expected 3, got 2" in message
    assert "--- FAIL" in result.summary


async def test_git_commit_without_changes_is_not_an_error(env) -> None:
    """回归：无改动时 `git commit` 退出码 1，但这不是失败。

    实测：bugfix 任务里"回归确认"类任务没有文件改动，每次提交都记一条空错误，
    并触发一次无意义的重试（6 次）。
    """
    registry, ctx, workspace = env
    assert (await registry.call("git", {"sub": "init"}, ctx)).ok
    (workspace / "a.txt").write_text("x", encoding="utf-8")
    first = await registry.call("git", {"sub": "commit", "message": "feat: a"}, ctx)
    assert first.ok, first.summary

    second = await registry.call("git", {"sub": "commit", "message": "feat: again"}, ctx)
    assert second.ok, second.summary
    assert "无改动" in second.summary


async def test_test_run_extracts_error_from_middle_of_output(env) -> None:
    """回归：失败详情在输出中段时，不能只回尾部汇总。

    实测：vitest 的 AssertionError 在中段，尾部是 "Tests 7 failed" 汇总，
    调试器只看到汇总，连续 3 轮猜错根因（"package.json 不是合法 JSON" 等）。
    """
    registry, ctx, _ = env
    fake = (
        "import sys; "
        "print(' RUN  v1.0'); "
        "print(' FAIL  tests/a.test.ts > formatJson > endsWith'); "
        "print('AssertionError: expected false to be true'); "
        "print('  at tests/a.test.ts:89:34'); "
        "print(' Test Files  1 failed (1)'); "
        "print('      Tests  7 failed | 2 passed (9)'); "
        "sys.exit(1)"
    )
    result = await registry.call(
        "test_run", {"suite": "test", "command": f"python3 -c \"{fake}\""}, ctx
    )
    assert not result.ok
    message = result.data["failures"][0]["message"]
    assert "AssertionError: expected false to be true" in message
    assert "at tests/a.test.ts:89:34" in message
