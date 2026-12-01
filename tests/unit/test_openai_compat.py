"""OpenAI 兼容客户端：用 respx 打真 HTTP 桩，覆盖解析、错误分类、重试、计量。"""

from __future__ import annotations

import os

import httpx
import pytest
import respx

from devagent.core.types import Usage
from devagent.errors import AuthError, BadRequestError, TransientProviderError
from devagent.llm.base import LLMRequest, Message, ToolSchema
from devagent.llm.openai_compat import OpenAICompatProvider, provider_from_env
from devagent.llm.pricing import ModelPrice, Pricing

URL = "https://api.test/v1/chat/completions"


def _provider(**kwargs: object) -> OpenAICompatProvider:
    defaults: dict[str, object] = {
        "model": "test-model",
        "api_key": "sk-test-123",
        "base_url": "https://api.test/v1",
        "retry_wait_s": 0.01,
    }
    defaults.update(kwargs)
    return OpenAICompatProvider(**defaults)  # type: ignore[arg-type]


def _ok_payload(text: str = "hello") -> dict[str, object]:
    return {
        "model": "test-model",
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20},
    }


async def test_success_parses_text_and_usage() -> None:
    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(200, json=_ok_payload()))
        response = await _provider().complete(LLMRequest(messages=[Message.user("hi")]))
    assert response.text == "hello"
    assert response.usage.prompt_tokens == 100
    assert response.usage.completion_tokens == 20
    assert response.usage.calls == 1


async def test_tool_calls_are_parsed() -> None:
    payload = {
        "choices": [
            {
                "message": {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "function": {"name": "emit_result", "arguments": '{"a": 1}'},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 6},
    }
    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(200, json=payload))
        response = await _provider().complete(LLMRequest(messages=[Message.user("x")]))
    assert response.tool_calls[0].name == "emit_result"
    assert response.tool_calls[0].arguments == {"a": 1}


async def test_broken_arguments_are_kept_raw() -> None:
    payload = {
        "choices": [
            {
                "message": {
                    "tool_calls": [
                        {"id": "c", "function": {"name": "f", "arguments": "{不是JSON"}}
                    ]
                },
                "finish_reason": "tool_calls",
            }
        ]
    }
    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(200, json=payload))
        response = await _provider().complete(LLMRequest(messages=[Message.user("x")]))
    assert "__raw_arguments__" in response.tool_calls[0].arguments


async def test_retries_on_429_then_succeeds() -> None:
    with respx.mock:
        route = respx.post(URL).mock(
            side_effect=[
                httpx.Response(429, text="rate limited"),
                httpx.Response(200, json=_ok_payload("recovered")),
            ]
        )
        response = await _provider().complete(LLMRequest(messages=[Message.user("x")]))
    assert response.text == "recovered"
    assert route.call_count == 2


async def test_retries_exhausted_raises_transient() -> None:
    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(503, text="down"))
        with pytest.raises(TransientProviderError):
            await _provider(max_attempts=2).complete(LLMRequest(messages=[Message.user("x")]))


async def test_auth_error_is_not_retried() -> None:
    with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(401, text="bad key"))
        with pytest.raises(AuthError):
            await _provider().complete(LLMRequest(messages=[Message.user("x")]))
    assert route.call_count == 1


async def test_bad_request_is_not_retried() -> None:
    with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(400, text="bad schema"))
        with pytest.raises(BadRequestError):
            await _provider().complete(LLMRequest(messages=[Message.user("x")]))
    assert route.call_count == 1


async def test_timeout_is_transient() -> None:
    with respx.mock:
        respx.post(URL).mock(side_effect=httpx.ConnectTimeout("timeout"))
        with pytest.raises(TransientProviderError):
            await _provider(max_attempts=1).complete(LLMRequest(messages=[Message.user("x")]))


async def test_payload_includes_tools_and_schema() -> None:
    with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(200, json=_ok_payload()))
        provider = _provider()
        await provider.complete(
            LLMRequest(
                messages=[Message.user("x")],
                tools=[ToolSchema(name="f", description="d", parameters={"type": "object"})],
                tool_choice="required",
            )
        )
        await provider.complete(
            LLMRequest(messages=[Message.user("x")], response_schema={"type": "object"})
        )
    first = route.calls[0].request
    second = route.calls[1].request
    import json

    body1 = json.loads(first.content)
    body2 = json.loads(second.content)
    assert body1["tools"][0]["function"]["name"] == "f"
    assert body1["tool_choice"] == "required"
    assert body2["response_format"] == {"type": "json_object"}


async def test_cost_is_computed_from_pricing() -> None:
    pricing = Pricing({"test-model": ModelPrice(prompt_per_mtok=1.0, completion_per_mtok=2.0)})
    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(200, json=_ok_payload()))
        response = await _provider(pricing=pricing).complete(
            LLMRequest(messages=[Message.user("x")])
        )
    # 100 prompt * 1/1e6 + 20 completion * 2/1e6 = 0.00014
    assert response.usage.cost_usd == pytest.approx(0.00014)


async def test_unknown_model_costs_zero() -> None:
    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(200, json=_ok_payload()))
        response = await _provider().complete(LLMRequest(messages=[Message.user("x")]))
    assert response.usage.cost_usd == 0.0


async def test_prompt_is_recorded_and_redacted(tmp_path) -> None:
    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(200, json=_ok_payload()))
        provider = _provider(record_dir=tmp_path)
        await provider.complete(
            LLMRequest(messages=[Message.user("api_key=sk-abcdef1234567890")])
        )
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    content = files[0].read_text(encoding="utf-8")
    assert "sk-abcdef1234567890" not in content


def test_estimate_tokens_is_positive() -> None:
    assert _provider().estimate_tokens("你好世界") >= 1


def test_usage_add_is_idempotent_for_zero() -> None:
    total = Usage()
    total.add(Usage())
    assert total.total_tokens == 0


def test_provider_from_env_can_be_called_twice(monkeypatch) -> None:
    """回归：早期实现读完就 pop，导致同进程第二次构造拿不到密钥。

    评测器串行跑多个任务正是这种用法，结果除第一个外全部 skip。
    """
    monkeypatch.setenv("DEVAGENT_LLM_API_KEY", "sk-test-123")
    monkeypatch.setenv("DEVAGENT_LLM_MODEL", "deepseek-flash")

    first = provider_from_env()
    assert os.environ.get("DEVAGENT_LLM_API_KEY") == "sk-test-123", "密钥不该被消费掉"

    second = provider_from_env()
    assert first is not second
    assert os.environ.get("DEVAGENT_LLM_API_KEY") == "sk-test-123"


def test_key_never_reaches_child_process_env(monkeypatch) -> None:
    """密钥不进子进程靠的是环境白名单，不是 pop。"""
    from devagent.sandbox.limits import build_env

    monkeypatch.setenv("DEVAGENT_LLM_API_KEY", "sk-test-123")
    env = build_env(home="/tmp/h", tmpdir="/tmp/t")
    assert "DEVAGENT_LLM_API_KEY" not in env


def test_deepseek_provider_has_own_defaults(monkeypatch) -> None:
    """回归：`--provider deepseek` 必须自带端点与模型默认值。

    早期只设 API key 的用户会打到 api.openai.com 并收到 401——报错像"密钥错了"，
    实际是端点错了。M7.0 干净复现时踩到。
    """
    from devagent.core.bootstrap import build_provider

    monkeypatch.setenv("DEVAGENT_LLM_API_KEY", "sk-test-123")
    monkeypatch.delenv("DEVAGENT_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("DEVAGENT_LLM_MODEL", raising=False)

    provider = build_provider("deepseek")
    assert provider.url.startswith("https://api.deepseek.com/v1")
    assert provider.model == "deepseek-flash"


def test_deepseek_env_overrides_defaults(monkeypatch) -> None:
    from devagent.core.bootstrap import build_provider

    monkeypatch.setenv("DEVAGENT_LLM_API_KEY", "sk-test-123")
    monkeypatch.setenv("DEVAGENT_LLM_BASE_URL", "https://example.test/v1")
    monkeypatch.setenv("DEVAGENT_LLM_MODEL", "custom-model")

    provider = build_provider("deepseek")
    assert provider.url.startswith("https://example.test/v1")
    assert provider.model == "custom-model"
