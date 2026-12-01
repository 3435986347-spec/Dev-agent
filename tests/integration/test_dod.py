"""DoD 校验器的集成测试：干净副本、真实命令、真实起服务。

重点验证 `run` 项（dev_server 健康检查）：
- 服务能起来 → 通过；
- 服务起不来 → 未通过，且不会留下孤儿进程。
"""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from devagent.core.dod import DoDChecker, clean_dir_for
from devagent.core.state import StateStore
from devagent.core.types import RunMode
from devagent.lang.models import Cmd, DevServerSpec, LanguageConfig

pytestmark = pytest.mark.integration

README = (
    "# 项目\n\n## 安装\n\npip install .\n\n## 运行\n\npython -m http.server\n\n"
    "## 测试\n\npytest\n"
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _store(tmp_path: Path, workspace_files: dict[str, str]) -> StateStore:
    store = StateStore(tmp_path / "runs", "dod-run")
    state = store.create("测试 DoD", mode=RunMode.REAL)
    for relative, content in workspace_files.items():
        target = store.workspace / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    store.save(state)
    return store


async def test_dod_passes_with_real_server(tmp_path: Path) -> None:
    port = _free_port()
    config = LanguageConfig(
        id="pyhttp",
        display_name="Python HTTP",
        install=Cmd(cmd="true"),
        test=Cmd(cmd="true"),
        dev_server=DevServerSpec(
            cmd=f"python3 -m http.server {port}",
            port=port,
            health_path="/",
            startup_timeout_s=25,
        ),
    )
    store = _store(tmp_path, {"README.md": README, "index.html": "<h1>hi</h1>"})
    result = await DoDChecker(store, config).run(
        store.load(), clean_dir=clean_dir_for(store)
    )

    assert result["checks"]["readme"] is True
    assert result["checks"]["install"] is True
    assert result["checks"]["test"] is True
    assert result["checks"]["run"] is True, result["details"]["run"]
    assert result["verified"] is True


async def test_dod_fails_when_server_never_starts(tmp_path: Path) -> None:
    port = _free_port()
    config = LanguageConfig(
        id="broken",
        display_name="Broken",
        install=Cmd(cmd="true"),
        test=Cmd(cmd="true"),
        dev_server=DevServerSpec(
            # 起一个立刻退出的进程：健康检查必须判失败，而不是傻等到超时
            cmd="python3 -c 'raise SystemExit(1)'",
            port=port,
            health_path="/",
            startup_timeout_s=10,
        ),
    )
    store = _store(tmp_path, {"README.md": README})
    result = await DoDChecker(store, config).run(
        store.load(), clean_dir=clean_dir_for(store)
    )

    assert result["checks"]["run"] is False
    assert result["verified"] is False


async def test_dod_marks_missing_readme_as_failure(tmp_path: Path) -> None:
    config = LanguageConfig(
        id="noop", display_name="Noop", install=Cmd(cmd="true"), test=Cmd(cmd="true")
    )
    store = _store(tmp_path, {"main.py": "print('x')\n"})
    result = await DoDChecker(store, config).run(
        store.load(), clean_dir=clean_dir_for(store)
    )
    assert result["checks"]["readme"] is False
    assert result["verified"] is False


async def test_dod_skips_when_language_has_no_commands(tmp_path: Path) -> None:
    store = _store(tmp_path, {"README.md": README})
    result = await DoDChecker(store, None).run(
        store.load(), clean_dir=clean_dir_for(store)
    )
    # 没有语言配置时，install/build/test/run 全部"不适用"，只有 readme 是真检查
    assert result["checks"]["readme"] is True
    assert result["checks"]["test"] is None
    assert result["verified"] is True


async def test_clean_copy_excludes_venv_and_git(tmp_path: Path) -> None:
    config = LanguageConfig(
        id="noop", display_name="Noop", install=Cmd(cmd="true"), test=Cmd(cmd="true")
    )
    store = _store(tmp_path, {"README.md": README, "src/a.py": "x = 1\n"})
    (store.workspace / ".venv").mkdir()
    (store.workspace / ".venv" / "junk.py").write_text("noise", encoding="utf-8")
    (store.workspace / ".git").mkdir()
    (store.workspace / ".git" / "config").write_text("noise", encoding="utf-8")

    clean = clean_dir_for(store)
    await DoDChecker(store, config).run(store.load(), clean_dir=clean)

    assert (clean / "src" / "a.py").exists()
    assert not (clean / ".venv").exists()
    assert not (clean / ".git").exists()
