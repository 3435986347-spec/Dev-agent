"""工具统一接口。

约定（三条硬规则，违反任何一条都会让编排层失稳）：
1. `summary` 必填 —— 模型只看这一行，不看几千行 stdout；
2. 参数用 Pydantic 模型校验，非法参数在进入执行前就被挡下；
3. 所有失败都映射成 `ToolCode`，不允许抛裸异常给模型。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from devagent.core.jsonschema import compact_schema
from devagent.core.types import Danger, RunMode, ToolCode, ToolResult
from devagent.lang.models import LanguageConfig
from devagent.llm.base import ToolSchema
from devagent.sandbox.base import Sandbox


class ToolContext(BaseModel):
    """工具执行时的环境。沙箱与策略在 M2 接入，这里先留出字段。"""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    run_id: str
    workspace: Path
    mode: RunMode = RunMode.REAL
    dry_run: bool = False
    sandbox: Sandbox | None = None
    language: LanguageConfig | None = None

    @property
    def artifacts_dir(self) -> Path:
        return self.workspace.parent / "artifacts"


@runtime_checkable
class Tool(Protocol):
    name: ClassVar[str]
    description: ClassVar[str]
    Args: ClassVar[type[BaseModel]]
    timeout_s: ClassVar[float]
    danger: ClassVar[Danger]

    async def __call__(self, args: Any, ctx: ToolContext) -> ToolResult: ...


def to_tool_schema(tool: Tool) -> ToolSchema:
    """把工具的 Args 模型转成 OpenAI function schema。"""
    return ToolSchema(
        name=tool.name,
        description=tool.description,
        parameters=compact_schema(tool.Args.model_json_schema()),
    )


class BaseTool:
    """工具基类：把"校验失败 → INVALID_ARGS"的样板收在一处。"""

    name: ClassVar[str] = ""
    description: ClassVar[str] = ""
    Args: ClassVar[type[BaseModel]] = BaseModel
    timeout_s: ClassVar[float] = 30.0
    danger: ClassVar[Danger] = Danger.SAFE

    async def __call__(self, args: Any, ctx: ToolContext) -> ToolResult:
        raise NotImplementedError

    # 便捷构造
    @staticmethod
    def ok(summary: str, **kwargs: Any) -> ToolResult:
        return ToolResult(ok=True, summary=summary, **kwargs)

    @staticmethod
    def fail(code: ToolCode, summary: str, **kwargs: Any) -> ToolResult:
        return ToolResult(ok=False, code=code, summary=summary, **kwargs)


class EmptyArgs(BaseModel):
    """无参数工具的占位 Args（避免用 dict 破坏 schema 生成）。"""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="", description="可选说明")
