"""Docker 后端测试。

本机没有 Docker，所以这些用例会 **skip 并写明原因**——skip 不算通过，
验收报告里必须如实记录。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from devagent.sandbox.base import SandboxError
from devagent.sandbox.docker import DockerSandbox

pytestmark = [pytest.mark.integration, pytest.mark.docker]


async def test_probe_reports_reason_when_unavailable() -> None:
    available, detail = await DockerSandbox.probe()
    assert isinstance(available, bool)
    assert detail
    if not available:
        assert "docker" in detail.lower()


async def test_docker_exec_roundtrip(tmp_path: Path, workspace: Path) -> None:
    available, detail = await DockerSandbox.probe()
    if not available:
        pytest.skip(f"Docker 不可用：{detail}")

    sandbox = DockerSandbox(workspace, run_id="it-docker")
    await sandbox.start()
    try:
        result = await sandbox.exec("echo container-ok")
        assert result.exit_code == 0
        assert "container-ok" in result.stdout

        (workspace / "hello.txt").write_text("mounted", encoding="utf-8")
        read_back = await sandbox.exec("cat hello.txt")
        assert read_back.stdout.strip() == "mounted"
    finally:
        await sandbox.stop()


async def test_docker_start_raises_when_unavailable(tmp_path: Path, workspace: Path) -> None:
    available, _detail = await DockerSandbox.probe()
    if available:
        pytest.skip("Docker 可用，此用例只验证不可用时的报错")

    sandbox = DockerSandbox(workspace, run_id="it-docker")
    with pytest.raises(SandboxError):
        await sandbox.start()
