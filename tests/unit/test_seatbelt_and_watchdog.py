"""seatbelt 后端与看门狗。

本机 `sandbox-exec` 被系统拒绝（见 docs/evidence/M7/10_seatbelt_blocked.log），
所以 seatbelt 的**真实验证**做不了。但"该报错时报错、该包成什么命令"这部分可以测，
而且必须测——否则一旦环境允许，它会以最糟糕的方式失败（静默不隔离）。
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from devagent.sandbox.base import SandboxError
from devagent.sandbox.seatbelt import SeatbeltSandbox, find_srt
from devagent.sandbox.watchdog import (
    ResourceLimits,
    WatchdogResult,
    available,
    sample_group,
    watch,
)


def _fake_srt(tmp_path: Path, exit_code: int = 0) -> Path:
    """造一个假的 srt：按 exit_code 退出，并把参数写进日志。"""
    script = tmp_path / "srt"
    log = tmp_path / "srt.log"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> "{log}"\n'
        f"exit {exit_code}\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def test_find_srt_returns_none_when_absent(monkeypatch) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.setattr(
        "devagent.sandbox.seatbelt.Path.is_file", lambda self: False, raising=False
    )
    assert find_srt() is None


def test_find_srt_prefers_path(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("shutil.which", lambda name: str(tmp_path / "srt"))
    assert find_srt() == str(tmp_path / "srt")


async def test_probe_reports_missing_srt(monkeypatch) -> None:
    monkeypatch.setattr("devagent.sandbox.seatbelt.find_srt", lambda: None)
    ok, detail = await SeatbeltSandbox.probe()
    assert ok is False
    assert "未找到 srt" in detail


async def test_probe_reports_apply_denied(monkeypatch, tmp_path: Path) -> None:
    """本机真实失败形态：srt 存在，但 sandbox_apply 被拒（exit 71）。"""
    fake = _fake_srt(tmp_path, exit_code=71)
    monkeypatch.setattr("devagent.sandbox.seatbelt.find_srt", lambda: str(fake))
    ok, detail = await SeatbeltSandbox.probe()
    assert ok is False
    assert "71" in detail


async def test_probe_succeeds_with_working_srt(monkeypatch, tmp_path: Path) -> None:
    fake = _fake_srt(tmp_path, exit_code=0)
    monkeypatch.setattr("devagent.sandbox.seatbelt.find_srt", lambda: str(fake))
    ok, detail = await SeatbeltSandbox.probe()
    assert ok is True
    assert "可用" in detail


async def test_start_raises_when_srt_missing(tmp_path: Path) -> None:
    sandbox = SeatbeltSandbox(tmp_path, run_id="t", srt_path=None)
    sandbox._srt = None  # 模拟找不到 srt
    with pytest.raises(SandboxError, match="未找到 srt"):
        await sandbox.start()


async def test_start_raises_when_apply_denied(monkeypatch, tmp_path: Path) -> None:
    fake = _fake_srt(tmp_path, exit_code=71)
    sandbox = SeatbeltSandbox(tmp_path, run_id="t", srt_path=str(fake))
    monkeypatch.setattr(
        SeatbeltSandbox, "probe", classmethod(lambda cls: _coro((False, "sandbox_apply 被拒")))
    )
    with pytest.raises(SandboxError, match="sandbox_apply"):
        await sandbox.start()


def _coro(value):  # type: ignore[no-untyped-def]
    async def _inner():  # type: ignore[no-untyped-def]
        return value

    return _inner()


def test_build_argv_wraps_with_settings(tmp_path: Path) -> None:
    """命令必须被包成 `srt --settings <file> -c <cmd>`，否则等于没隔离。"""
    sandbox = SeatbeltSandbox(tmp_path, run_id="t", srt_path="/usr/bin/srt")
    sandbox._home = tmp_path / "home"
    sandbox._tmp = tmp_path / "tmp"
    sandbox._settings_dir = tmp_path / "settings"
    sandbox._settings_dir.mkdir()

    argv = sandbox._build_argv("echo hi", None)

    assert argv[0] == "/usr/bin/srt"
    assert argv[1] == "--settings"
    assert Path(argv[2]).is_file()
    assert argv[3:] == ["-c", "echo hi"]

    settings = Path(argv[2]).read_text(encoding="utf-8")
    assert "allowedDomains" in settings
    assert '"allowedDomains": []' in settings.replace("\n", "").replace("  ", "")


def test_build_argv_install_profile_allows_pypi(tmp_path: Path) -> None:
    sandbox = SeatbeltSandbox(tmp_path, run_id="t", srt_path="/usr/bin/srt")
    sandbox._home = tmp_path / "home"
    sandbox._tmp = tmp_path / "tmp"
    sandbox._settings_dir = tmp_path / "settings"
    sandbox._settings_dir.mkdir()

    argv = sandbox._build_argv("pip install x", "install")
    assert "pypi.org" in Path(argv[2]).read_text(encoding="utf-8")


def test_info_reports_shared_kernel_limitation(tmp_path: Path) -> None:
    sandbox = SeatbeltSandbox(tmp_path, run_id="t", srt_path="/usr/bin/srt")
    info = sandbox.info()
    assert info.backend == "seatbelt"
    assert any("共享内核" in item for item in info.warnings)


# --------------------------------------------------------------------------- #
# 看门狗
# --------------------------------------------------------------------------- #
def test_watchdog_available() -> None:
    ok, detail = available()
    assert ok is True
    assert "psutil" in detail


def test_sample_group_returns_numbers() -> None:
    memory_mb, processes = sample_group(os.getpgrp())
    assert memory_mb >= 0
    assert processes >= 1


async def test_watchdog_kills_on_process_limit(tmp_path: Path) -> None:
    import asyncio

    limits = ResourceLimits(max_memory_mb=4096, max_processes=1)
    process = await asyncio.create_subprocess_exec(
        "/bin/sh", "-c", "sleep 5 & sleep 5 & wait", start_new_session=True
    )
    outcome = WatchdogResult()
    try:
        await asyncio.wait_for(
            watch(
                process,
                limits,
                on_exceed=lambda: os.killpg(os.getpgid(process.pid), 9),
                result=outcome,
            ),
            timeout=10,
        )
        await process.wait()
    finally:
        if process.returncode is None:
            process.kill()
    assert outcome.killed is True
    assert "processes" in outcome.reason
