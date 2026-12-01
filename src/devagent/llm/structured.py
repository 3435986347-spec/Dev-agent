"""结构化输出：把不可靠的模型文本变成可靠的 Pydantic 对象。

三层降级（每层都记录 `llm_degraded` 事件，便于统计各模型稳定性）：
    1. native tool calling —— 让模型调用唯一函数 emit_result，参数即结果；
    2. JSON mode          —— response_format=json_object + 提示里内嵌 schema；
    3. 纯文本提取          —— 从文本里扫第一个平衡的 JSON 对象。

任何一层校验失败，都把 `ValidationError` 压成一行回灌给模型再试。
全部失败抛 `StructuredOutputError`，由 Runner 决定是换策略还是 blocked。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from enum import StrEnum
from typing import Any, TypeVar

import structlog
from pydantic import BaseModel, ValidationError

from devagent.core.events import EventSink
from devagent.core.jsonschema import compact_schema
from devagent.core.types import EventKind, Phase, Usage
from devagent.errors import BadRequestError, ProviderError, StructuredOutputError
from devagent.llm.base import LLMProvider, LLMRequest, LLMResponse, Message, ToolSchema

log = structlog.get_logger(__name__)

TModel = TypeVar("TModel", bound=BaseModel)

EMIT_TOOL = "emit_result"
_SCHEMA_HINT_LIMIT = 4000
_MAX_LENGTH_BUMPS = 2
_MAX_TOKENS_CEILING = 32_000


def _looks_truncated(candidate: dict[str, Any] | None) -> bool:
    """工具参数 JSON 被截断时，解析器会留下 __raw_arguments__ 标记。"""
    return candidate is not None and "__raw_arguments__" in candidate


class Strategy(StrEnum):
    TOOL = "tool"
    JSON = "json"
    TEXT = "text"


_ORDER: tuple[Strategy, ...] = (Strategy.TOOL, Strategy.JSON, Strategy.TEXT)


def extract_json_object(text: str) -> dict[str, Any] | None:
    """从任意文本中扫出第一个括号平衡的 JSON 对象。"""
    if not text:
        return None
    start = text.find("{")
    while start >= 0:
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    try:
                        parsed = json.loads(text[start : index + 1])
                    except json.JSONDecodeError:
                        break
                    return parsed if isinstance(parsed, dict) else None
        start = text.find("{", start + 1)
    return None


_TOOL_CONSTRAINT = (
    "\n\n【输出约束】本阶段唯一可用的函数是 `emit_result`，"
    "必须通过它提交结构化结果。不要调用 fs_read / shell_exec 等任何其它函数，"
    "也不要读取文件或执行命令——所需信息已经在下面的输入里。"
)


def _with_tool_constraint(messages: list[Message]) -> list[Message]:
    if messages and messages[0].role == "system":
        first = messages[0]
        return [
            Message(role="system", content=(first.content or "") + _TOOL_CONSTRAINT),
            *messages[1:],
        ]
    return [Message(role="system", content=_TOOL_CONSTRAINT.strip()), *messages]


def format_validation_error(exc: ValidationError, limit: int = 6) -> str:
    parts: list[str] = []
    for error in exc.errors()[:limit]:
        location = ".".join(str(item) for item in error.get("loc", ())) or "<root>"
        parts.append(f"{location}: {error.get('msg', 'invalid')}")
    return "; ".join(parts)


class LLMClient:
    """Provider 之上的一层薄封装：计量、留痕、结构化。

    编排层只跟它打交道，这样换 provider 不影响任何阶段代码。
    """

    def __init__(
        self,
        provider: LLMProvider,
        *,
        events: EventSink | None = None,
        on_usage: Callable[[Usage], None] | None = None,
    ) -> None:
        self.provider = provider
        self.events = events
        self.on_usage = on_usage

    # ------------------------------------------------------------------ #
    async def complete(
        self,
        req: LLMRequest,
        *,
        role: str = "",
        phase: Phase = Phase.CLARIFY,
        step: int = 0,
    ) -> LLMResponse:
        if role and "role" not in req.metadata:
            req.metadata["role"] = role
        self._emit(
            EventKind.LLM_CALL,
            phase,
            step,
            {
                "role": role or req.metadata.get("role", ""),
                "model": getattr(self.provider, "model", self.provider.name),
                "messages": len(req.messages),
                "tools": [tool.name for tool in req.tools or []],
                "temperature": req.temperature,
                "max_tokens": req.max_tokens,
            },
        )
        try:
            response = await self.provider.complete(req)
        except ProviderError as exc:
            self._emit(
                EventKind.ERROR,
                phase,
                step,
                {"where": "llm", "error": str(exc), "retryable": exc.retryable},
            )
            raise

        if self.on_usage is not None and response.usage.calls:
            self.on_usage(response.usage)

        self._emit(
            EventKind.LLM_RESPONSE,
            phase,
            step,
            {
                "finish_reason": response.finish_reason,
                "prompt_tokens": response.usage.prompt_tokens,
                "completion_tokens": response.usage.completion_tokens,
                "tool_calls": [call.name for call in response.tool_calls],
                "text_preview": response.text[:300],
            },
        )
        return response

    # ------------------------------------------------------------------ #
    async def structured(
        self,
        messages: list[Message],
        schema: type[TModel],
        *,
        role: str,
        task: str,
        attempts: int = 3,
        temperature: float = 0.2,
        max_tokens: int = 12000,
        phase: Phase = Phase.CLARIFY,
        step: int = 0,
    ) -> TModel:
        schema_json = compact_schema(schema.model_json_schema())
        convo = list(messages)
        feedback = ""
        last_error = ""
        budget = max_tokens
        length_bumps = 0
        attempt = 0

        # 推理模型（deepseek-flash 等）会把大部分 completion 预算花在 reasoning 上，
        # 结果是 JSON 被从中间截断。这不是"模型不听话"，是预算不够，所以要
        # 单独给"截断"一条重试通道，并且不消耗正常的纠错次数。
        while attempt < attempts:
            strategy = _ORDER[min(attempt, len(_ORDER) - 1)]
            request = self._build_request(
                convo, schema, schema_json, strategy, temperature, budget, role, task
            )
            try:
                response = await self.complete(request, role=role, phase=phase, step=step)
            except BadRequestError as exc:
                # 某些端点不支持 tools / response_format：降级而不是失败
                last_error = f"{strategy}: {exc}"
                self._degraded(phase, step, role, strategy, attempt, last_error)
                attempt += 1
                continue

            truncated = response.finish_reason == "length"
            candidate, extract_hint = self._extract(response)
            if truncated or _looks_truncated(candidate):
                if length_bumps < _MAX_LENGTH_BUMPS:
                    length_bumps += 1
                    budget = min(budget * 2, _MAX_TOKENS_CEILING)
                    last_error = f"{strategy}: 输出被截断（finish_reason=length）"
                    self._degraded(phase, step, role, strategy, attempt, last_error)
                    convo = [
                        *convo,
                        Message(role="assistant", content=(response.text or "")[:800]),
                        Message(
                            role="user",
                            content=(
                                "上一次输出因长度上限被截断，JSON 不完整。"
                                "请精简内容（少写解释、只保留必要字段）后重新完整输出。"
                            ),
                        ),
                    ]
                    continue
                last_error = f"{strategy}: 输出反复被截断"
                attempt += 1
                continue

            if candidate is None:
                last_error = f"{strategy}: {extract_hint or '响应里没有可解析的 JSON'}"
                feedback = last_error
            else:
                try:
                    return schema.model_validate(candidate)
                except ValidationError as exc:
                    last_error = format_validation_error(exc)
                    feedback = last_error

            self._degraded(phase, step, role, strategy, attempt, last_error)
            convo = [
                *convo,
                Message(role="assistant", content=(response.text or "")[:1500]),
                Message(
                    role="user",
                    content=(
                        f"上一次输出不合法：{feedback[:600]}\n"
                        "请修正后重新输出，只给结果，不要解释。"
                    ),
                ),
            ]
            attempt += 1

        raise StructuredOutputError(f"{role} 的结构化输出失败: {last_error}")

    # ------------------------------------------------------------------ #
    def _build_request(
        self,
        convo: list[Message],
        schema: type[BaseModel],
        schema_json: dict[str, Any],
        strategy: Strategy,
        temperature: float,
        max_tokens: int,
        role: str,
        task: str,
    ) -> LLMRequest:
        messages = list(convo)
        tools: list[ToolSchema] | None = None
        tool_choice: str | None = None
        response_schema: dict[str, Any] | None = None

        if strategy is Strategy.TOOL:
            tools = [
                ToolSchema(
                    name=EMIT_TOOL,
                    description=(
                        f"提交「{task}」的结构化结果。这是本阶段唯一可用的函数，"
                        "不要调用文件读写或命令执行类函数。"
                    ),
                    parameters=schema_json,
                )
            ]
            tool_choice = "required"
            # 角色提示词里会写"用 fs_read 定位代码"，但这一层只暴露了 emit_result。
            # 不加这条硬约束，模型会调用根本不存在的工具（实测会调 shell_exec/fs_read）。
            messages = _with_tool_constraint(messages)
        else:
            if strategy is Strategy.JSON:
                response_schema = schema_json
            instruction = (
                "请只输出一个 JSON 对象，符合以下 JSON Schema，"
                "不要任何解释或代码块标记。\n"
                f"{json.dumps(schema_json, ensure_ascii=False)[:_SCHEMA_HINT_LIMIT]}"
            )
            # 与上一轮的纠错提示合并成一条，避免连续两条 user 消息浪费上下文
            if messages and messages[-1].role == "user":
                last = messages[-1]
                messages = [
                    *messages[:-1],
                    Message(role="user", content=f"{last.content or ''}\n\n{instruction}"),
                ]
            else:
                messages.append(Message(role="user", content=instruction))

        return LLMRequest(
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            response_schema=response_schema,
            temperature=temperature,
            max_tokens=max_tokens,
            metadata={"role": role, "schema": schema.__name__, "task": task[:80]},
        )

    @staticmethod
    def _extract(response: LLMResponse) -> tuple[dict[str, Any] | None, str]:
        """返回 (候选对象, 失败提示)。

        模型调了别的函数时，绝不能把它的参数当结果——否则会拿
        shell_exec 的 {command, timeout_s} 去校验 RootCause，报出一堆
        "缺少字段/多余字段"的误导性错误。
        """
        if response.tool_calls:
            for call in response.tool_calls:
                if call.name in (EMIT_TOOL, ""):
                    return call.arguments, ""
            names = [call.name for call in response.tool_calls]
            log.warning("unexpected_tool_call", expected=EMIT_TOOL, got=names)
            return None, (
                f"你调用了不可用的函数 {names}。本阶段只能调用 {EMIT_TOOL}，"
                "请把结果作为它的参数提交，不要调用其它函数"
            )
        return extract_json_object(response.text), ""


    def _degraded(
        self,
        phase: Phase,
        step: int,
        role: str,
        strategy: Strategy,
        attempt: int,
        error: str,
    ) -> None:
        log.warning(
            "llm_degraded", role=role, strategy=strategy.value, attempt=attempt, error=error
        )
        self._emit(
            EventKind.LLM_DEGRADED,
            phase,
            step,
            {
                "role": role,
                "strategy": strategy.value,
                "attempt": attempt,
                "error": error[:300],
            },
        )

    def _emit(
        self, kind: EventKind, phase: Phase, step: int, payload: dict[str, Any]
    ) -> None:
        if self.events is None:
            return
        self.events.append(kind, phase=phase, step=step, payload=payload)
