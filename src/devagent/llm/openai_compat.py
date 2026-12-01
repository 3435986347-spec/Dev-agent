"""OpenAI 兼容协议客户端（自写，约 200 行）。

为什么不用官方 SDK：
- 需要兼容任意 `base_url`（DeepSeek / vLLM / Ollama / 官方），并对各家的
  `tool_choice`、`response_format` 差异做降级；
- 需要精确控制重试边界与计量口径，把"哪些错可重试"写死在我们自己的分类里。

协议面：POST {base_url}/chat/completions
"""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import structlog
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from devagent.core.redact import redact, redact_obj
from devagent.core.types import Usage
from devagent.errors import (
    AuthError,
    BadRequestError,
    ProviderError,
    TransientProviderError,
)
from devagent.llm.base import LLMRequest, LLMResponse, Message, ToolCall
from devagent.llm.pricing import Pricing

log = structlog.get_logger(__name__)

_TRANSIENT_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})
_AUTH_STATUS = frozenset({401, 403})
DEFAULT_BASE_URL = "https://api.openai.com/v1"


class OpenAICompatProvider:
    name = "openai-compat"

    def __init__(
        self,
        *,
        model: str,
        api_key: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout_s: float = 120.0,
        max_attempts: int = 3,
        retry_wait_s: float = 1.0,
        pricing: Pricing | None = None,
        record_dir: Path | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model = model
        self._api_key = api_key or ""
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._max_attempts = max(1, max_attempts)
        self._retry_wait_s = retry_wait_s
        self._pricing = pricing or Pricing()
        self._record_dir = record_dir
        self._record_seq = 0
        self._client = client
        self._owns_client = client is None
        self._unknown_price_warned = False

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    @property
    def url(self) -> str:
        return f"{self._base_url}/chat/completions"

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout_s)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> OpenAICompatProvider:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    # ------------------------------------------------------------------ #
    # 协议
    # ------------------------------------------------------------------ #
    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    @staticmethod
    def _message_payload(message: Message) -> dict[str, Any]:
        if message.role == "tool":
            return {
                "role": "tool",
                "tool_call_id": message.tool_call_id or "",
                "content": message.content or "",
            }
        if message.role == "assistant" and message.tool_calls:
            return {
                "role": "assistant",
                "content": message.content or "",
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.name,
                            "arguments": json.dumps(call.arguments, ensure_ascii=False),
                        },
                    }
                    for call in message.tool_calls
                ],
            }
        payload: dict[str, Any] = {"role": message.role, "content": message.content or ""}
        if message.name:
            payload["name"] = message.name
        return payload

    def _payload(self, req: LLMRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [self._message_payload(m) for m in req.messages],
            "temperature": req.temperature,
            "max_tokens": req.max_tokens,
            "stream": False,
        }
        if req.tools:
            payload["tools"] = [tool.to_openai() for tool in req.tools]
            payload["tool_choice"] = req.tool_choice or "auto"
        elif req.response_schema is not None:
            payload["response_format"] = {"type": "json_object"}
        if req.stop:
            payload["stop"] = req.stop
        return payload

    # ------------------------------------------------------------------ #
    # 调用与重试
    # ------------------------------------------------------------------ #
    async def _post_once(self, payload: dict[str, Any], req: LLMRequest) -> dict[str, Any]:
        client = self._get_client()
        try:
            response = await client.post(
                self.url,
                json=payload,
                headers=self._headers(),
                timeout=req.timeout_s or self._timeout_s,
            )
        except httpx.TimeoutException as exc:
            raise TransientProviderError(f"请求超时: {exc}") from exc
        except httpx.TransportError as exc:
            raise TransientProviderError(f"网络错误: {exc}") from exc

        status = response.status_code
        if status in _TRANSIENT_STATUS:
            raise TransientProviderError(f"HTTP {status}: {redact(response.text[:400])}")
        if status in _AUTH_STATUS:
            raise AuthError(f"鉴权失败 HTTP {status}: {redact(response.text[:300])}")
        if status >= 400:
            raise BadRequestError(f"HTTP {status}: {redact(response.text[:500])}")
        try:
            data: dict[str, Any] = response.json()
        except json.JSONDecodeError as exc:
            raise ProviderError("响应不是合法 JSON") from exc
        return data

    async def _post_with_retry(
        self, payload: dict[str, Any], req: LLMRequest
    ) -> dict[str, Any]:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self._max_attempts),
            wait=wait_exponential_jitter(multiplier=self._retry_wait_s, max=8),
            retry=retry_if_exception_type(TransientProviderError),
            reraise=True,
        ):
            with attempt:
                return await self._post_once(payload, req)
        raise TransientProviderError("重试耗尽且未产生响应")

    def _parse(self, data: dict[str, Any]) -> LLMResponse:
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError(f"响应缺少 choices: {redact(json.dumps(data)[:300])}")
        choice = choices[0] or {}
        message = choice.get("message") or {}
        text = message.get("content") or ""

        tool_calls: list[ToolCall] = []
        for index, raw_call in enumerate(message.get("tool_calls") or []):
            function = raw_call.get("function") or {}
            raw_args = function.get("arguments")
            arguments: dict[str, Any]
            if isinstance(raw_args, dict):
                arguments = raw_args
            elif isinstance(raw_args, str) and raw_args.strip():
                try:
                    parsed = json.loads(raw_args)
                    arguments = parsed if isinstance(parsed, dict) else {"value": parsed}
                except json.JSONDecodeError:
                    arguments = {"__raw_arguments__": raw_args}
            else:
                arguments = {}
            tool_calls.append(
                ToolCall(
                    id=str(raw_call.get("id") or f"call_{index}"),
                    name=str(function.get("name") or ""),
                    arguments=arguments,
                )
            )

        raw_usage = data.get("usage") or {}
        details = raw_usage.get("prompt_tokens_details") or {}
        completion_details = raw_usage.get("completion_tokens_details") or {}
        # DeepSeek 用 prompt_cache_hit_tokens，OpenAI 用 prompt_tokens_details.cached_tokens
        cached = int(
            details.get("cached_tokens")
            or raw_usage.get("prompt_cache_hit_tokens")
            or 0
        )
        usage = Usage(
            prompt_tokens=int(raw_usage.get("prompt_tokens") or 0),
            completion_tokens=int(raw_usage.get("completion_tokens") or 0),
            cached_tokens=cached,
            reasoning_tokens=int(completion_details.get("reasoning_tokens") or 0),
            calls=1,
        )
        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            finish_reason=str(choice.get("finish_reason") or "stop"),
            usage=usage,
            model=str(data.get("model") or self.model),
        )

    async def complete(self, req: LLMRequest) -> LLMResponse:
        started = time.perf_counter()
        payload = self._payload(req)
        data = await self._post_with_retry(payload, req)
        response = self._parse(data)

        cost, known = self._pricing.cost(
            response.model, response.usage, at=datetime.now(UTC)
        )
        response.usage.cost_usd = cost
        response.usage.cost_known = known
        if not known and not self._unknown_price_warned:
            self._unknown_price_warned = True
            log.warning("model_price_unknown", model=response.model)

        if response.finish_reason == "length":
            # 推理模型很容易把 token 花在思考上，导致输出被截断而"看起来成功了"
            log.warning(
                "response_truncated",
                model=response.model,
                completion_tokens=response.usage.completion_tokens,
                reasoning_tokens=response.usage.reasoning_tokens,
            )

        self._record(req, response, (time.perf_counter() - started) * 1000)
        return response

    def estimate_tokens(self, text: str) -> int:
        return max(1, int(len(text) / 3))

    # ------------------------------------------------------------------ #
    # 请求留痕（用于回放与排错，落盘前脱敏）
    # ------------------------------------------------------------------ #
    def _record(self, req: LLMRequest, resp: LLMResponse, duration_ms: float) -> None:
        if self._record_dir is None:
            return
        self._record_seq += 1
        role = req.metadata.get("role", "unknown")
        schema = req.metadata.get("schema", "raw")
        name = f"{self._record_seq:03d}-{role}-{schema}.json"
        payload = {
            "request": req.model_dump(exclude={"timeout_s"}),
            "response": {
                "text": resp.text,
                "tool_calls": [c.model_dump() for c in resp.tool_calls],
                "finish_reason": resp.finish_reason,
                "usage": resp.usage.model_dump(),
                "model": resp.model,
            },
            "duration_ms": round(duration_ms, 1),
        }
        try:
            self._record_dir.mkdir(parents=True, exist_ok=True)
            (self._record_dir / name).write_text(
                json.dumps(redact_obj(payload), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:  # 留痕失败不应影响主流程
            log.warning("prompt_record_failed", error=str(exc))


def provider_from_env(
    *,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    pricing: Pricing | None = None,
    record_dir: Path | None = None,
) -> OpenAICompatProvider:
    """从环境变量构造 Provider。

    **不删除**环境变量。早期版本读一次就 pop，理由是"避免被子进程继承"，
    但真正挡住子进程的是沙箱的环境白名单（`sandbox/limits.ENV_ALLOWLIST`），
    pop 只带来副作用：同一进程里第二次构造 provider 就拿不到密钥了
    （评测器串行跑多个任务，于是除第一个外全部 skip）。
    """
    resolved_key = api_key or os.environ.get("DEVAGENT_LLM_API_KEY") or os.environ.get(
        "OPENAI_API_KEY", ""
    )

    resolved_model = model or os.environ.get("DEVAGENT_LLM_MODEL") or "deepseek-chat"
    resolved_base = base_url or os.environ.get("DEVAGENT_LLM_BASE_URL") or DEFAULT_BASE_URL
    return OpenAICompatProvider(
        model=resolved_model,
        api_key=resolved_key,
        base_url=resolved_base,
        pricing=pricing,
        record_dir=record_dir,
    )
