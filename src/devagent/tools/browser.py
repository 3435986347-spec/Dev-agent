"""浏览器工具：用 Playwright 验证前端交互。

为什么需要它：HTTP 测试能证明"接口返回了 HTML"，但证明不了"点按钮真的会发请求"。
前端 bug 绝大多数在 JS 里，只有真的在浏览器里点一下才能发现。

安全约束（重要）：
- **只允许访问本机回环地址**（`127.0.0.1` / `localhost` / `::1`）。这个工具是给
  "验证自己起的服务"用的，不是给 agent 上网的；
- 截图落在 `runs/<id>/artifacts/screenshots/`，作为证据留存；
- 浏览器进程由本工具管理，结束时关闭，不留孤儿。

已知限制：本机 Chromium 自带沙箱，在外层 Seatbelt 里可能因嵌套沙箱失败。
本机 seatbelt 不可用（见 docs/evidence/M7/10_seatbelt_blocked.log），所以这条未验证。
"""

from __future__ import annotations

import contextlib
import time
from typing import Any, ClassVar, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field

from devagent.core.types import Danger, ToolCode, ToolResult
from devagent.tools.base import BaseTool, ToolContext

_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}

Action = Literal["open", "click", "fill", "text", "assert_text", "screenshot", "wait_for"]


class BrowserArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Action = Field(description="要执行的动作")
    url: str | None = Field(default=None, description="open 时的地址（仅限本机回环）")
    selector: str | None = Field(default=None, description="CSS 选择器")
    value: str | None = Field(default=None, description="fill 的内容 / assert_text 期望文本")
    timeout_ms: int = Field(default=10_000, description="单步超时（毫秒）")


class _Session:
    """一个 run 复用一个浏览器上下文，避免每步都冷启动。"""

    def __init__(self) -> None:
        self.playwright: Any | None = None
        self.browser: Any | None = None
        self.page: Any | None = None

    async def ensure(self) -> None:
        if self.page is not None:
            return
        from playwright.async_api import async_playwright

        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.chromium.launch(headless=True)
        self.page = await self.browser.new_page()

    async def close(self) -> None:
        with contextlib.suppress(Exception):  # 关闭失败不应影响主流程
            if self.browser is not None:
                await self.browser.close()
        with contextlib.suppress(Exception):
            if self.playwright is not None:
                await self.playwright.stop()
        self.page = self.browser = self.playwright = None


_SESSIONS: dict[str, _Session] = {}


def session_for(run_id: str) -> _Session:
    return _SESSIONS.setdefault(run_id, _Session())


async def close_sessions() -> None:
    for session in list(_SESSIONS.values()):
        await session.close()
    _SESSIONS.clear()


class BrowserTool(BaseTool):
    name: ClassVar[str] = "browser"
    description: ClassVar[str] = (
        "在真实浏览器里验证前端：open 打开本机页面、click 点击、fill 填表、"
        "text 取文本、assert_text 断言文本、screenshot 截图、wait_for 等元素出现。"
        "只能访问 127.0.0.1 / localhost。"
    )
    Args = BrowserArgs
    timeout_s = 120.0
    danger = Danger.EXEC

    async def __call__(self, args: BrowserArgs, ctx: ToolContext) -> ToolResult:
        if args.action == "open":
            if not args.url:
                return self.fail(ToolCode.INVALID_ARGS, "open 需要 url")
            host = urlparse(args.url).hostname or ""
            if host not in _ALLOWED_HOSTS:
                return self.fail(
                    ToolCode.DENIED,
                    f"只允许访问本机回环地址，拒绝 {host}",
                )

        session = session_for(ctx.run_id)
        try:
            await session.ensure()
        except Exception as exc:  # noqa: BLE001
            return self.fail(
                ToolCode.SANDBOX_ERROR,
                f"浏览器启动失败（Playwright/Chromium 未就绪）: {exc}",
            )
        assert session.page is not None
        page = session.page

        try:
            return await self._dispatch(args, ctx, page)
        except Exception as exc:  # noqa: BLE001 - 统一转成工具错误，别让异常冒到状态机
            return self.fail(ToolCode.INTERNAL, f"{args.action} 失败: {type(exc).__name__}: {exc}")

    async def _dispatch(self, args: BrowserArgs, ctx: ToolContext, page: object) -> ToolResult:
        started = time.perf_counter()
        timeout = args.timeout_ms

        if args.action == "open":
            await page.goto(args.url, timeout=timeout, wait_until="domcontentloaded")  # type: ignore[attr-defined]
            title = await page.title()  # type: ignore[attr-defined]
            body = (await page.inner_text("body"))[:400]  # type: ignore[attr-defined]
            summary = f"打开 {args.url}：title={title!r}"
            data = {"url": args.url, "title": title, "text": body}

        elif args.action == "click":
            if not args.selector:
                return self.fail(ToolCode.INVALID_ARGS, "click 需要 selector")
            await page.click(args.selector, timeout=timeout)  # type: ignore[attr-defined]
            summary = f"点击 {args.selector}"
            data = {"selector": args.selector}

        elif args.action == "fill":
            if not args.selector or args.value is None:
                return self.fail(ToolCode.INVALID_ARGS, "fill 需要 selector 与 value")
            await page.fill(args.selector, args.value, timeout=timeout)  # type: ignore[attr-defined]
            summary = f"在 {args.selector} 填入 {args.value[:40]!r}"
            data = {"selector": args.selector, "value": args.value}

        elif args.action == "text":
            if not args.selector:
                return self.fail(ToolCode.INVALID_ARGS, "text 需要 selector")
            text = await page.inner_text(args.selector, timeout=timeout)  # type: ignore[attr-defined]
            summary = f"{args.selector} 的文本：{text[:80]!r}"
            data = {"selector": args.selector, "text": text}

        elif args.action == "assert_text":
            if not args.selector or args.value is None:
                return self.fail(ToolCode.INVALID_ARGS, "assert_text 需要 selector 与 value")
            text = await page.inner_text(args.selector, timeout=timeout)  # type: ignore[attr-defined]
            if args.value not in text:
                return self.fail(
                    ToolCode.INTERNAL,
                    f"断言失败：{args.selector} 的文本 {text[:120]!r} 不含 {args.value!r}",
                )
            summary = f"断言通过：{args.selector} 含 {args.value!r}"
            data = {"selector": args.selector, "text": text}

        elif args.action == "wait_for":
            if not args.selector:
                return self.fail(ToolCode.INVALID_ARGS, "wait_for 需要 selector")
            await page.wait_for_selector(args.selector, timeout=timeout)  # type: ignore[attr-defined]
            summary = f"{args.selector} 已出现"
            data = {"selector": args.selector}

        else:  # screenshot
            directory = ctx.artifacts_dir / "screenshots"
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / f"shot-{int(time.time() * 1000)}.png"
            await page.screenshot(path=str(target), full_page=True)  # type: ignore[attr-defined]
            summary = f"截图已保存：{target.name}"
            data = {"path": str(target)}

        return ToolResult(
            ok=True,
            code=ToolCode.OK,
            summary=summary[:240],
            duration_ms=int((time.perf_counter() - started) * 1000),
            data=data,
        )


__all__ = ["BrowserTool", "close_sessions", "session_for"]
