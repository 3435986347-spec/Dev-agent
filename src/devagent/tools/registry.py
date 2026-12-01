"""工具注册表：统一分发、参数校验、超时、事件留痕。

所有工具调用都必须经过这里。编排层不允许直接 new 一个工具来调，
否则超时、计量、策略、事件会各自漏一处。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable
from typing import Any, Protocol

import structlog
from pydantic import ValidationError

from devagent.core.events import EventSink
from devagent.core.redact import redact
from devagent.core.types import Danger, EventKind, Phase, ToolCode, ToolResult
from devagent.llm.base import ToolSchema
from devagent.tools.base import Tool, ToolContext, to_tool_schema

log = structlog.get_logger(__name__)


class PolicyHook(Protocol):
    """策略钩子。M2 接入完整策略引擎；返回 None 表示放行，返回字符串表示拒绝原因。"""

    def check(self, tool: str, args: dict[str, Any]) -> str | None: ...


def _preview_args(args: dict[str, Any], limit: int = 400) -> dict[str, Any]:
    """事件里只留参数预览，避免把整份文件内容写进 jsonl。"""
    preview: dict[str, Any] = {}
    for key, value in args.items():
        if isinstance(value, str) and len(value) > limit:
            preview[key] = f"{redact(value[:limit])}…(+{len(value) - limit} chars)"
        else:
            preview[key] = value
    return preview


class ToolRegistry:
    def __init__(
        self,
        tools: Iterable[Tool | type[Tool]],
        *,
        events: EventSink | None = None,
        policy: PolicyHook | None = None,
    ) -> None:
        self._tools: dict[str, Tool] = {}
        for item in tools:
            instance: Tool = item() if isinstance(item, type) else item
            if not instance.name:
                raise ValueError(f"工具缺少 name: {instance!r}")
            self._tools[instance.name] = instance
        self._events = events
        self._policy = policy

    # ------------------------------------------------------------------ #
    def names(self) -> list[str]:
        return sorted(self._tools)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def schemas(self, allow: set[str] | None = None) -> list[ToolSchema]:
        selected = [
            tool
            for name, tool in sorted(self._tools.items())
            if allow is None or name in allow
        ]
        return [to_tool_schema(tool) for tool in selected]

    def allow_set(self, allow: set[str] | None) -> set[str]:
        return set(self._tools) if allow is None else allow & set(self._tools)

    # ------------------------------------------------------------------ #
    async def call(
        self,
        name: str,
        args: dict[str, Any],
        ctx: ToolContext,
        *,
        phase: Phase = Phase.IMPLEMENT,
        step: int = 0,
    ) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(
                ok=False,
                code=ToolCode.NOT_FOUND,
                summary=f"未知工具: {name}（可用: {', '.join(self.names())}）",
            )

        if self._policy is not None:
            denial = self._policy.check(name, args)
            if denial:
                return ToolResult(ok=False, code=ToolCode.POLICY_BLOCKED, summary=denial)

        try:
            parsed = tool.Args.model_validate(args)
        except ValidationError as exc:
            details = "; ".join(
                f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}"
                for err in exc.errors()[:5]
            )
            return ToolResult(
                ok=False,
                code=ToolCode.INVALID_ARGS,
                summary=f"{name} 参数不合法: {details}",
            )

        self._emit(
            EventKind.TOOL_CALL,
            phase,
            step,
            {"tool": name, "danger": str(tool.danger), "args": _preview_args(args)},
        )

        started = time.perf_counter()
        result: ToolResult
        try:
            result = await asyncio.wait_for(tool(parsed, ctx), timeout=tool.timeout_s)
        except TimeoutError:
            result = ToolResult(
                ok=False,
                code=ToolCode.TIMEOUT,
                summary=f"{name} 超时（{tool.timeout_s:.0f}s）",
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("tool_failed", tool=name)
            result = ToolResult(
                ok=False,
                code=ToolCode.INTERNAL,
                summary=f"{name} 内部错误: {redact(str(exc))[:300]}",
            )

        duration_ms = int((time.perf_counter() - started) * 1000)
        result.duration_ms = duration_ms

        self._emit(
            EventKind.TOOL_RESULT,
            phase,
            step,
            {
                "tool": name,
                "ok": result.ok,
                "code": str(result.code),
                "summary": result.summary,
                "duration_ms": duration_ms,
                "truncated": result.truncated,
                "simulated": result.simulated,
            },
        )
        return result

    # ------------------------------------------------------------------ #
    def _emit(
        self, kind: EventKind, phase: Phase, step: int, payload: dict[str, Any]
    ) -> None:
        if self._events is None:
            return
        self._events.append(kind, phase=phase, step=step, payload=payload)


__all__ = ["Danger", "PolicyHook", "ToolRegistry"]
