"""LLM 抽象层：请求/响应模型与 Provider 协议。

业务代码只依赖这里的 `LLMProvider`，不依赖任何厂商 SDK。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from devagent.core.types import Usage


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None
    name: str | None = None

    @classmethod
    def system(cls, text: str) -> Message:
        return cls(role="system", content=text)

    @classmethod
    def user(cls, text: str) -> Message:
        return cls(role="user", content=text)


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolSchema(BaseModel):
    """OpenAI function calling 的函数描述。"""

    name: str
    description: str
    parameters: dict[str, Any] = Field(default_factory=dict)

    def to_openai(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class LLMRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    messages: list[Message]
    tools: list[ToolSchema] | None = None
    tool_choice: Literal["auto", "required", "none"] | None = None
    response_schema: dict[str, Any] | None = None
    temperature: float = 0.2
    max_tokens: int = 4096
    stop: list[str] | None = None
    timeout_s: float = 120.0
    metadata: dict[str, str] = Field(default_factory=dict)


class LLMResponse(BaseModel):
    text: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    finish_reason: str = "stop"
    usage: Usage = Field(default_factory=Usage)
    model: str = ""
    raw: dict[str, Any] | None = None


class LLMDelta(BaseModel):
    text: str = ""
    done: bool = False


@runtime_checkable
class LLMProvider(Protocol):
    """最小契约：一次请求一次响应。

    流式是可选的（`StreamingProvider`），因为编排层只需要完整响应。
    """

    name: str

    async def complete(self, req: LLMRequest) -> LLMResponse: ...

    def estimate_tokens(self, text: str) -> int: ...


@runtime_checkable
class StreamingProvider(Protocol):
    def stream(self, req: LLMRequest) -> AsyncIterator[LLMDelta]: ...
