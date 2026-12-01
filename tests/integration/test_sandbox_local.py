"""Local 沙箱集成测试：真执行、真超时、真截断、真隔离。

这些用例会启动真实子进程，所以打 `integration` 标记。
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from devagent.errors import PathEscapeError
from devagent.sandbox.base import SandboxError
from devagent.sandbox.local import LocalSandbox

pytestmark = pytest.mark.integration


@pytest.fixture
async def sandbox(tmp_path: Path, workspace: Path):
    box = LocalSandbox(workspace, run_id="it", temp_root=tmp_path / "sandbox")
    await box.start()
    try:
        yield box
    finally:
        await box.stop()


async def test_exec_returns_stdout_and_exit_code(sandbox: LocalSandbox) -> None:
    result = await sandbox.exec("echo hello && exit 0")
    assert result.exit_code == 0
    assert "hello" in result.stdout
    assert not result.timed_out


async def test_nonzero_exit_is_reported(sandbox: LocalSandbox) -> None:
    result = await sandbox.exec("exit 7")
    assert result.exit_code == 7
    assert not result.ok


async def test_home_is_isolated(sandbox: LocalSandbox) -> None:
    result = await sandbox.exec("echo $HOME")
    home = result.stdout.strip()
    assert "devagent-it" in home or "sandbox" in home
    assert home != str(Path.home())


async def test_cwd_is_workspace(sandbox: LocalSandbox) -> None:
    result = await sandbox.exec("pwd")
    assert result.stdout.strip() == str(sandbox.host_path("."))


async def test_timeout_kills_process_group(sandbox: LocalSandbox) -> None:
    started = time.perf_counter()
    result = await sandbox.exec("sleep 30", timeout_s=1)
    elapsed = time.perf_counter() - started
    assert result.timed_out
    assert result.killed_by == "timeout"
    assert elapsed < 6, f"超时控制失效，实际耗时 {elapsed:.1f}s"


async def test_output_is_truncated(sandbox: LocalSandbox) -> None:
    result = await sandbox.exec("python3 -c \"print('x'*50000)\"")
    assert result.truncated
    assert len(result.stdout) < 20_000
    assert "已省略" in result.stdout


async def test_env_allowlist_blocks_secrets(sandbox: LocalSandbox) -> None:
    result = await sandbox.exec(
        "env | grep DEVAGENT_SECRET || echo NOT_FOUND",
        env={"DEVAGENT_SECRET": "leak", "CUSTOM_FLAG": "ok"},
    )
    assert "NOT_FOUND" in result.stdout
    assert "leak" not in result.stdout


async def test_explicit_env_is_passed(sandbox: LocalSandbox) -> None:
    result = await sandbox.exec("echo $CUSTOM_FLAG", env={"CUSTOM_FLAG": "ok"})
    assert "ok" in result.stdout


async def test_cwd_escape_is_rejected(sandbox: LocalSandbox) -> None:
    with pytest.raises(SandboxError):
        await sandbox.exec("pwd", cwd="../..")


async def test_host_path_escape_is_rejected(sandbox: LocalSandbox) -> None:
    with pytest.raises(PathEscapeError):
        sandbox.host_path("../outside.txt")


async def test_stdin_is_passed(sandbox: LocalSandbox) -> None:
    result = await sandbox.exec("cat", stdin="from-stdin")
    assert result.stdout.strip() == "from-stdin"


async def test_info_reports_limitations(sandbox: LocalSandbox) -> None:
    info = sandbox.info()
    assert info.backend == "local"
    assert info.available
    assert any("网络" in warning for warning in info.warnings)


async def test_stop_cleans_temp_root(tmp_path: Path, workspace: Path) -> None:
    box = LocalSandbox(workspace, run_id="cleanup", temp_root=tmp_path / "cleanup")
    await box.start()
    root = box.temp_root
    assert root is not None and root.exists()
    await box.stop()
    assert not root.exists()
