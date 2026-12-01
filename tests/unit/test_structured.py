from __future__ import annotations

import pytest
from pydantic import BaseModel, Field

from devagent.core.types import Usage
from devagent.errors import BadRequestError, StructuredOutputError
from devagent.llm.base import Message
from devagent.llm.mock import MockProvider, ScriptedProvider, json_response, text_response
from devagent.llm.structured import LLMClient, extract_json_object


class Design(BaseModel):
    stack: str
    modules: list[str] = Field(min_length=2)


def _client(provider: object) -> LLMClient:
    return LLMClient(provider)  # type: ignore[arg-type]


async def test_text_json_is_accepted() -> None:
    provider = MockProvider(
        lambda _req: json_response({"stack": "python", "modules": ["api", "store"]})
    )
    result = await _client(provider).structured(
        [Message.user("设计")], Design, role="architect", task="设计"
    )
    assert result.stack == "python"
    assert len(provider.calls) == 1
    assert provider.calls[0].tools is not None, "第一次应优先尝试 tool calling"


async def test_validation_error_is_fed_back_and_recovers() -> None:
    provider = ScriptedProvider(
        [
            text_response("这不是 JSON"),
            json_response({"stack": "python", "modules": ["a", "b"]}),
        ]
    )
    result = await _client(provider).structured(
        [Message.user("x")], Design, role="architect", task="设计"
    )
    assert result.modules == ["a", "b"]
    assert len(provider.calls) == 2
    assert "不合法" in (provider.calls[1].messages[-1].content or "")


async def test_all_attempts_fail_raises() -> None:
    provider = ScriptedProvider(
        [json_response({"stack": "py", "modules": ["only-one"]})] * 3
    )
    with pytest.raises(StructuredOutputError, match="modules"):
        await _client(provider).structured(
            [Message.user("x")], Design, role="architect", task="设计"
        )


async def test_tools_unsupported_degrades_to_json_mode() -> None:
    seen: list[bool] = []

    def responder(req: object) -> object:
        has_tools = bool(getattr(req, "tools", None))
        seen.append(has_tools)
        if has_tools:
            raise BadRequestError("HTTP 400: tool_choice not supported")
        return json_response({"stack": "python", "modules": ["a", "b"]})

    provider = MockProvider(responder)  # type: ignore[arg-type]
    result = await _client(provider).structured(
        [Message.user("x")], Design, role="architect", task="设计"
    )
    assert result.stack == "python"
    assert seen == [True, False]


async def test_usage_callback_receives_each_call() -> None:
    totals: list[int] = []
    provider = MockProvider(
        lambda _req: json_response({"stack": "python", "modules": ["a", "b"]})
    )
    client = LLMClient(provider, on_usage=lambda usage: totals.append(usage.calls))
    await client.structured([Message.user("x")], Design, role="architect", task="设计")
    assert totals == [1]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": 1}', {"a": 1}),
        ('前言\n```json\n{"a": {"b": 2}}\n```\n后记', {"a": {"b": 2}}),
        ('{"a": "带 } 的字符串"}', {"a": "带 } 的字符串"}),
        ("没有 JSON", None),
        ("{坏掉的", None),
    ],
)
def test_extract_json_object(text: str, expected: dict[str, object] | None) -> None:
    assert extract_json_object(text) == expected


def test_usage_accumulates() -> None:
    total = Usage()
    total.add(Usage(prompt_tokens=10, completion_tokens=5, cost_usd=0.1, calls=1))
    total.add(Usage(prompt_tokens=20, completion_tokens=7, cost_usd=0.2, calls=1))
    assert total.total_tokens == 42
    assert total.calls == 2
    assert abs(total.cost_usd - 0.3) < 1e-9
