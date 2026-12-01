"""测试与 dry-run 用的 Provider。

- `MockProvider`：由回调决定响应，适合按角色路由的固定夹具；
- `ScriptedProvider`：按脚本逐条返回（可插入异常），适合验证重试与降级路径。

它们只用于单测与 `--dry-run`，真实运行必须用 `OpenAICompatProvider`。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

from devagent.core.types import Usage
from devagent.errors import ProviderError
from devagent.llm.base import LLMRequest, LLMResponse

Responder = Callable[[LLMRequest], LLMResponse]


def text_response(text: str, *, model: str = "mock-1") -> LLMResponse:
    return LLMResponse(text=text, model=model, usage=Usage(calls=1))


def json_response(payload: dict[str, Any], *, model: str = "mock-1") -> LLMResponse:
    return text_response(json.dumps(payload, ensure_ascii=False), model=model)


class MockProvider:
    name = "mock"

    def __init__(self, responder: Responder, *, model: str = "mock-1") -> None:
        self._responder = responder
        self.model = model
        self.calls: list[LLMRequest] = []

    async def complete(self, req: LLMRequest) -> LLMResponse:
        self.calls.append(req)
        response = self._responder(req)
        if response.usage.calls == 0:
            response.usage = response.usage.model_copy(update={"calls": 1})
        if not response.model:
            response.model = self.model
        return response

    def estimate_tokens(self, text: str) -> int:
        return max(1, int(len(text) / 3))


class ScriptedProvider:
    """按脚本返回。脚本元素可以是 LLMResponse，也可以是异常实例（会被抛出）。"""

    name = "scripted"

    def __init__(
        self,
        script: Sequence[LLMResponse | Exception],
        *,
        model: str = "scripted-1",
    ) -> None:
        self._script = list(script)
        self._index = 0
        self.model = model
        self.calls: list[LLMRequest] = []

    async def complete(self, req: LLMRequest) -> LLMResponse:
        self.calls.append(req)
        if self._index >= len(self._script):
            raise ProviderError("脚本已耗尽")
        item = self._script[self._index]
        self._index += 1
        if isinstance(item, Exception):
            raise item
        return item

    def estimate_tokens(self, text: str) -> int:
        return max(1, int(len(text) / 3))
