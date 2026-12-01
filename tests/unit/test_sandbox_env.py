"""沙箱环境构造的单元测试（不起子进程）。

重点盯一个真实踩过的坑：agent 自己的 `.venv/bin` 不能出现在子进程 PATH 里，
否则生成项目的 `uv run pytest` 会借用我们仓库的 pytest，"没装依赖也能通过"。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from devagent.sandbox.limits import build_env, strip_agent_venv, truncate_output


def test_strip_agent_venv_removes_own_prefix() -> None:
    venv_bin = str(Path(sys.prefix) / "bin")
    path = f"{venv_bin}{os.pathsep}/usr/bin{os.pathsep}/bin"
    cleaned = strip_agent_venv(path)
    assert venv_bin not in cleaned.split(os.pathsep)
    assert "/usr/bin" in cleaned.split(os.pathsep)


def test_strip_agent_venv_keeps_other_entries() -> None:
    path = f"/opt/homebrew/bin{os.pathsep}/usr/bin"
    assert strip_agent_venv(path) == path


def test_strip_agent_venv_handles_empty_segments() -> None:
    assert strip_agent_venv("") == ""
    assert strip_agent_venv(f"/usr/bin{os.pathsep}{os.pathsep}") == "/usr/bin"


def test_build_env_isolates_home_and_strips_venv(monkeypatch) -> None:
    venv_bin = str(Path(sys.prefix) / "bin")
    monkeypatch.setenv("PATH", f"{venv_bin}{os.pathsep}/usr/bin")
    env = build_env(home="/tmp/h", tmpdir="/tmp/t")
    assert env["HOME"] == "/tmp/h"
    assert env["TMPDIR"] == "/tmp/t"
    assert venv_bin not in env["PATH"].split(os.pathsep)


def test_build_env_drops_sensitive_keys() -> None:
    env = build_env(
        home="/tmp/h",
        tmpdir="/tmp/t",
        extra={"MY_API_KEY": "secret", "NORMAL": "ok"},
    )
    assert "MY_API_KEY" not in env
    assert env["NORMAL"] == "ok"


def test_truncate_output_keeps_head_and_tail() -> None:
    text = "A" * 20000 + "TAIL"
    out, cut = truncate_output(text)
    assert cut
    assert out.startswith("A" * 100)
    assert out.endswith("TAIL")
    assert "已省略" in out


def test_truncate_output_noop_for_small() -> None:
    out, cut = truncate_output("short")
    assert out == "short"
    assert not cut
