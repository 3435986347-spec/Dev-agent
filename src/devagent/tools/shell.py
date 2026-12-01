"""Shell 工具：所有命令执行都经过沙箱。

工具本身不做策略判断（那是 registry + policy 的职责），只负责：
- 把命令交给沙箱；
- 把结果翻译成 `ToolResult`（含超时、截断、退出码）；
- 给出一行能看懂的 summary。
"""

from __future__ import annotations

from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from devagent.core.types import Danger, ToolCode, ToolResult
from devagent.sandbox.base import SandboxError
from devagent.tools.base import BaseTool, ToolContext

MAX_TIMEOUT_S = 900.0


def _first_line(text: str, limit: int = 160) -> str:
    for line in text.strip().splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:limit]
    return ""


class ShellArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cmd: str = Field(description="要执行的 shell 命令，在工作区内执行")
    cwd: str = Field(default=".", description="相对工作区的执行目录")
    timeout_s: float = Field(default=120.0, ge=1, le=MAX_TIMEOUT_S)
    env: dict[str, str] = Field(
        default_factory=dict, description="追加的环境变量（敏感键名会被丢弃）"
    )


class ShellExec(BaseTool):
    name: ClassVar[str] = "shell_exec"
    description: ClassVar[str] = (
        "在沙箱内执行 shell 命令。超时会杀掉整个进程组；输出超过 12KB 会被截断（保留头尾）"
    )
    Args = ShellArgs
    timeout_s = MAX_TIMEOUT_S
    danger = Danger.EXEC

    async def __call__(self, args: ShellArgs, ctx: ToolContext) -> ToolResult:
        if ctx.sandbox is None:
            return self.fail(ToolCode.SANDBOX_ERROR, "沙箱未初始化，无法执行命令")

        try:
            result = await ctx.sandbox.exec(
                args.cmd,
                cwd=args.cwd,
                timeout_s=args.timeout_s,
                env=args.env,
            )
        except SandboxError as exc:
            return self.fail(ToolCode.SANDBOX_ERROR, f"沙箱执行失败: {exc}")

        if result.timed_out:
            return ToolResult(
                ok=False,
                code=ToolCode.TIMEOUT,
                summary=f"命令超时（{args.timeout_s:.0f}s），已终止进程组",
                stdout=result.stdout,
                stderr=result.stderr,
                exit_code=result.exit_code,
                duration_ms=result.duration_ms,
                truncated=result.truncated,
            )

        ok = result.exit_code == 0
        if ok:
            summary = f"命令成功（{result.duration_ms}ms）"
            first = _first_line(result.stdout)
            if first:
                summary += f"：{first}"
        else:
            summary = f"退出码 {result.exit_code}"
            first = _first_line(result.stderr) or _first_line(result.stdout)
            if first:
                summary += f"：{first}"

        return ToolResult(
            ok=ok,
            code=ToolCode.OK if ok else ToolCode.INTERNAL,
            summary=summary[:220],
            stdout=result.stdout,
            stderr=result.stderr,
            exit_code=result.exit_code,
            duration_ms=result.duration_ms,
            truncated=result.truncated,
        )
