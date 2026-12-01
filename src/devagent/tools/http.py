"""HTTP 工具：验证本地服务与（受策略允许的）外部接口。

两条安全约束：
1. 默认**不跟随重定向** —— 否则策略只校验了第一跳，后面可以跳到任意主机；
2. 响应体截断到 64KB —— 避免一个 100MB 的下载把上下文打爆。

网络可达性本身由策略层控制（`network` 规则），这里不重复判断。
"""

from __future__ import annotations

from typing import ClassVar, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from devagent.core.types import Danger, ToolCode, ToolResult
from devagent.tools.base import BaseTool, ToolContext

MAX_BODY_BYTES = 64 * 1024
_HEADER_ALLOWLIST = {"content-type", "content-length", "location", "server", "date"}


class HttpArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"] = "GET"
    url: str = Field(description="完整 URL；外部主机需策略允许")
    headers: dict[str, str] = Field(default_factory=dict)
    body: str | None = Field(default=None, description="请求体（字符串）")
    timeout_s: float = Field(default=30.0, ge=1, le=120)


class HttpRequest(BaseTool):
    name: ClassVar[str] = "http_request"
    description: ClassVar[str] = (
        "发起 HTTP 请求（不跟随重定向，响应体截断 64KB）。用于验证本地服务是否真的起来了"
    )
    Args = HttpArgs
    timeout_s = 120.0
    danger = Danger.NETWORK

    async def __call__(self, args: HttpArgs, ctx: ToolContext) -> ToolResult:
        try:
            async with httpx.AsyncClient(follow_redirects=False) as client:
                response = await client.request(
                    args.method,
                    args.url,
                    headers=args.headers,
                    content=args.body.encode("utf-8") if args.body else None,
                    timeout=args.timeout_s,
                )
        except httpx.TimeoutException:
            return self.fail(ToolCode.TIMEOUT, f"请求超时（{args.timeout_s:.0f}s）: {args.url}")
        except httpx.HTTPError as exc:
            return self.fail(ToolCode.INTERNAL, f"请求失败: {type(exc).__name__}: {exc}")

        raw = response.content[:MAX_BODY_BYTES]
        truncated = len(response.content) > MAX_BODY_BYTES
        body = raw.decode("utf-8", errors="replace")
        headers = {
            key: value
            for key, value in response.headers.items()
            if key.lower() in _HEADER_ALLOWLIST
        }
        ok = 200 <= response.status_code < 400

        return ToolResult(
            ok=ok,
            code=ToolCode.OK if ok else ToolCode.INTERNAL,
            summary=(
                f"{args.method} {args.url} → {response.status_code}"
                f"（{len(response.content)} 字节）"
            ),
            stdout=body,
            truncated=truncated,
            data={
                "status": response.status_code,
                "headers": headers,
                "body": body,
                "truncated": truncated,
            },
        )
