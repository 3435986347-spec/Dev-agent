"""路径含空格的专项测试。

本仓库根目录就叫 `coding agent`，带空格。空格是 shell 拼接、Docker `-v`、
`uv run` 路径解析的经典雷区，必须有专门用例盯着，不能靠"碰巧没炸"。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from devagent.core.events import EventStore
from devagent.sandbox.local import LocalSandbox
from devagent.tools.base import ToolContext
from devagent.tools.fs import FS_TOOLS
from devagent.tools.registry import ToolRegistry
from devagent.tools.shell import ShellExec

pytestmark = pytest.mark.integration


@pytest.fixture
async def spaced_workspace(tmp_path: Path) -> Path:
    target = tmp_path / "my project dir" / "workspace with spaces"
    target.mkdir(parents=True)
    return target


async def test_exec_in_path_with_spaces(spaced_workspace: Path, tmp_path: Path) -> None:
    sandbox = LocalSandbox(
        spaced_workspace, run_id="spaces", temp_root=tmp_path / "sb spaces"
    )
    await sandbox.start()
    try:
        result = await sandbox.exec("pwd")
        assert result.exit_code == 0
        # 测试里一次 resolve 可忽略（macOS 的 /var -> /private/var 需要它才能对齐）
        expected = str(spaced_workspace.resolve())  # noqa: ASYNC240
        assert result.stdout.strip() == expected
        assert result.stdout.strip() == expected
    finally:
        await sandbox.stop()


async def test_write_and_run_file_in_path_with_spaces(
    spaced_workspace: Path, tmp_path: Path
) -> None:
    sandbox = LocalSandbox(spaced_workspace, run_id="spaces", temp_root=tmp_path / "sb")
    await sandbox.start()
    try:
        events = EventStore(tmp_path / "run", "spaces")
        registry = ToolRegistry([*FS_TOOLS, ShellExec], events=events)
        ctx = ToolContext(run_id="spaces", workspace=spaced_workspace, sandbox=sandbox)

        written = await registry.call(
            "fs_write", {"path": "hello world.py", "content": "print('ok')\n"}, ctx
        )
        assert written.ok, written.summary

        run = await registry.call(
            "shell_exec", {"cmd": "python3 'hello world.py'"}, ctx
        )
        assert run.ok, run.summary
        assert "ok" in run.stdout
    finally:
        await sandbox.stop()


async def test_git_in_path_with_spaces(spaced_workspace: Path, tmp_path: Path) -> None:
    from devagent.tools.git import GitTool

    sandbox = LocalSandbox(spaced_workspace, run_id="spaces", temp_root=tmp_path / "sb")
    await sandbox.start()
    try:
        events = EventStore(tmp_path / "run2", "spaces")
        registry = ToolRegistry([GitTool], events=events)
        ctx = ToolContext(run_id="spaces", workspace=spaced_workspace, sandbox=sandbox)
        result = await registry.call("git", {"sub": "init"}, ctx)
        assert result.ok, result.summary
        assert (spaced_workspace / ".git").exists()
    finally:
        await sandbox.stop()
