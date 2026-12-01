"""浏览器工具与 dev_server 解析。

浏览器那部分只在 integration 里真起 Chromium；单元测试只验"该拒的拒绝"。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from devagent.tools.base import ToolContext
from devagent.tools.browser import BrowserArgs, BrowserTool


def _ctx(tmp_path: Path) -> ToolContext:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    # run_id 用目录名：浏览器会话按 run_id 缓存，测试之间必须隔离，
    # 否则会拿到上一个事件循环里的 page（跨 loop 复用必炸）
    return ToolContext(run_id=tmp_path.name, workspace=workspace, dry_run=False)


async def test_browser_rejects_non_loopback(tmp_path: Path) -> None:
    """只允许本机回环：这个工具是给"验证自己起的服务"用的，不是上网入口。"""
    tool = BrowserTool()
    result = await tool(
        BrowserArgs(action="open", url="https://example.com"), _ctx(tmp_path)
    )
    assert not result.ok
    assert result.code.value == "DENIED"
    assert "example.com" in result.summary


async def test_browser_rejects_public_ip(tmp_path: Path) -> None:
    tool = BrowserTool()
    result = await tool(BrowserArgs(action="open", url="http://1.1.1.1/"), _ctx(tmp_path))
    assert not result.ok


def test_free_port_is_bindable() -> None:
    import socket

    from devagent.core.dod import _free_port

    port = _free_port()
    assert 1024 < port < 65536
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", port))  # 能绑上说明真的空着


# --------------------------------------------------------------------------- #
# dev_server 解析优先级
# --------------------------------------------------------------------------- #
def _checker(tmp_path: Path):  # type: ignore[no-untyped-def]
    from devagent.core.dod import DoDChecker
    from devagent.core.state import StateStore
    from devagent.lang.registry import LanguageRegistry

    store = StateStore(tmp_path / "runs", "dod")
    state = store.create("x")
    return DoDChecker(store, LanguageRegistry.load().get("python")), state


def test_dev_server_task_declaration_wins(tmp_path: Path) -> None:
    checker, state = _checker(tmp_path)
    state.dev_server = {"cmd": "uvicorn app:app --port $PORT", "smoke_path": "/api"}
    server = checker._resolve_dev_server(state, tmp_path)
    assert server is not None
    assert server.cmd.startswith("uvicorn")
    assert server.smoke_path == "/api"


def test_dev_server_manifest_used_when_task_silent(tmp_path: Path) -> None:
    checker, state = _checker(tmp_path)
    manifest_dir = tmp_path / ".devagent"
    manifest_dir.mkdir()
    (manifest_dir / "serve.json").write_text(
        json.dumps({"cmd": "python -m http.server $PORT", "health_path": "/"}),
        encoding="utf-8",
    )
    server = checker._resolve_dev_server(state, tmp_path)
    assert server is not None
    assert server.cmd.startswith("python -m http.server")


def test_dev_server_none_when_nothing_declared(tmp_path: Path) -> None:
    """python.yaml 故意不带默认 dev_server：同语言不同框架，猜不准。"""
    checker, state = _checker(tmp_path)
    assert checker._resolve_dev_server(state, tmp_path) is None


def test_dev_server_invalid_declaration_falls_back(tmp_path: Path) -> None:
    checker, state = _checker(tmp_path)
    state.dev_server = {"cmd": 123}  # 类型不对
    assert checker._resolve_dev_server(state, tmp_path) is None


@pytest.mark.integration
def test_browser_really_renders(tmp_path: Path) -> None:
    """真起 Chromium：打开一段 HTML、点按钮、断言文本变化、截图。

    用本地 http 服务而不是 file://：工具只允许回环地址，这是刻意的——
    `file://` 能读任意本地文件，等于绕过沙箱。
    """
    import asyncio
    import subprocess

    from devagent.core.dod import _free_port
    from devagent.tools.browser import close_sessions

    ctx = _ctx(tmp_path)
    page = tmp_path / "page.html"
    page.write_text(
        "<html><body><button id='b' onclick=\"document.getElementById('t').textContent='clicked'\">"
        "go</button><div id='t'>idle</div></body></html>",
        encoding="utf-8",
    )
    port = _free_port()
    server = subprocess.Popen(
        ["python3", "-m", "http.server", str(port), "--directory", str(tmp_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    tool = BrowserTool()

    async def scenario() -> None:
        opened = await tool(
            BrowserArgs(action="open", url=f"http://127.0.0.1:{port}/page.html"), ctx
        )
        assert opened.ok, opened.summary
        clicked = await tool(BrowserArgs(action="click", selector="#b"), ctx)
        assert clicked.ok, clicked.summary
        text = await tool(BrowserArgs(action="text", selector="#t"), ctx)
        assert text.ok and "clicked" in str(text.data["text"])
        shot = await tool(BrowserArgs(action="screenshot"), ctx)
        assert shot.ok, shot.summary
        shot_path = Path(str(shot.data["path"]))
        assert shot_path.exists()  # noqa: ASYNC240 - 一次路径检查可忽略
        await close_sessions()

    try:
        asyncio.run(scenario())
    finally:
        server.terminate()
        server.wait(timeout=10)


async def test_browser_validates_required_fields(tmp_path: Path) -> None:
    """参数不全时给出明确错误，而不是让 Playwright 抛个看不懂的异常。"""
    tool = BrowserTool()
    ctx = _ctx(tmp_path)
    for args in (
        BrowserArgs(action="click"),
        BrowserArgs(action="fill", selector="#x"),
        BrowserArgs(action="text"),
        BrowserArgs(action="assert_text", selector="#x"),
        BrowserArgs(action="wait_for"),
        BrowserArgs(action="open"),
    ):
        result = await tool(args, ctx)
        assert not result.ok, args
        assert result.code.value == "INVALID_ARGS"


def test_resource_limits_from_env(monkeypatch) -> None:
    from devagent.sandbox.watchdog import ResourceLimits

    monkeypatch.setenv("DEVAGENT_MAX_MEMORY_MB", "512")
    monkeypatch.setenv("DEVAGENT_MAX_PROCESSES", "64")
    limits = ResourceLimits.from_env()
    assert limits.max_memory_mb == 512
    assert limits.max_processes == 64


def test_resource_limits_ignore_bad_values(monkeypatch) -> None:
    from devagent.sandbox.watchdog import ResourceLimits

    monkeypatch.setenv("DEVAGENT_MAX_MEMORY_MB", "not-a-number")
    assert ResourceLimits.from_env().max_memory_mb == 2048


@pytest.mark.integration
def test_browser_assert_text_failure_is_reported(tmp_path: Path) -> None:
    """断言失败必须返回 ok=False 并带出实际文本，否则 agent 不知道差在哪。"""
    import asyncio
    import subprocess

    from devagent.core.dod import _free_port
    from devagent.tools.browser import close_sessions

    ctx = _ctx(tmp_path)
    page = tmp_path / "p.html"
    page.write_text("<div id='t'>actual</div>", encoding="utf-8")
    port = _free_port()
    server = subprocess.Popen(
        ["python3", "-m", "http.server", str(port), "--directory", str(tmp_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    tool = BrowserTool()

    async def scenario() -> None:
        await tool(BrowserArgs(action="open", url=f"http://127.0.0.1:{port}/p.html"), ctx)
        result = await tool(
            BrowserArgs(action="assert_text", selector="#t", value="expected"), ctx
        )
        assert not result.ok
        assert "actual" in result.summary
        await close_sessions()

    try:
        asyncio.run(scenario())
    finally:
        server.terminate()
        server.wait(timeout=10)
