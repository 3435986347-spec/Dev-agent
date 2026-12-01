"""Git 工具：只暴露白名单子命令，且拒绝会丢历史的参数。

为什么不给 `shell_exec` 让模型自己拼 git：
- `git push --force`、`git reset --hard` 这类操作一旦执行就无法撤销；
- 白名单把"能做什么"写死在代码里，比提示词里的"不要强推"可靠。
"""

from __future__ import annotations

import shlex
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from devagent.core.types import Danger, ToolCode, ToolResult
from devagent.sandbox.base import SandboxError
from devagent.tools.base import BaseTool, ToolContext

GitSub = Literal[
    "init",
    "status",
    "diff",
    "log",
    "show",
    "add",
    "commit",
    "checkout",
    "reset",
    "branch",
    "rev-parse",
    "ls-files",
    "stash",
    "rm",
]

# 明确禁止的参数组合（策略层也会拦，这里是第二道防线）
_FORBIDDEN: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("reset", ("--hard",)),
    ("checkout", ("-f", "--force")),
    ("rm", ("-rf", "-fr")),
)


def _first(text: str, limit: int = 160) -> str:
    for line in text.strip().splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:limit]
    return ""


class GitArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sub: GitSub = Field(description="git 子命令（白名单内）")
    args: list[str] = Field(default_factory=list, description="子命令参数")
    message: str = Field(default="", description="commit message（sub=commit 时必填）")


class GitTool(BaseTool):
    name: ClassVar[str] = "git"
    description: ClassVar[str] = (
        "执行白名单内的 git 操作。commit 会自动带上本次运行的 trailer；"
        "reset --hard / checkout -f / rm -rf 一律拒绝"
    )
    Args = GitArgs
    timeout_s = 120.0
    danger = Danger.WRITE

    async def __call__(self, args: GitArgs, ctx: ToolContext) -> ToolResult:
        for sub, flags in _FORBIDDEN:
            if args.sub == sub and any(flag in args.args for flag in flags):
                return self.fail(
                    ToolCode.DENIED,
                    f"git {sub} {'/'.join(flags)} 会不可逆地丢改动，已拒绝",
                )

        if args.sub == "commit" and not args.message.strip():
            return self.fail(ToolCode.INVALID_ARGS, "git commit 需要 message")

        if ctx.sandbox is None:
            return self.fail(ToolCode.SANDBOX_ERROR, "沙箱未初始化")

        command = self._build(args, ctx.run_id)
        try:
            result = await ctx.sandbox.exec(command, timeout_s=60.0)
        except SandboxError as exc:
            return self.fail(ToolCode.SANDBOX_ERROR, f"git 执行失败: {exc}")

        ok = result.exit_code == 0
        summary = (
            f"git {args.sub} 成功"
            if ok
            else f"git {args.sub} 失败（退出码 {result.exit_code}）：{_first(result.stderr)}"
        )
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

    # 沙箱的 HOME 是隔离的，没有 ~/.gitconfig；不注入身份就 commit 不了
    IDENTITY = ("-c", "user.name=DevAgent", "-c", "user.email=devagent@local")

    def _build(self, args: GitArgs, run_id: str) -> str:
        identity = " ".join(self.IDENTITY)
        if args.sub == "commit":
            # `git commit -am` 只能提交**已跟踪**文件，新建文件会得到
            # "nothing added to commit"（退出码 1，且提示在 stdout，stderr 为空）。
            # 所以这里先 add -A，再用 -m 提交；模型传来的 -am/-m 参数一律忽略，
            # 避免出现两个 message 参数。
            message = f"{args.message}\n\nDevAgent-Run: {run_id}"
            return (
                f"git {identity} add -A && "
                f"git {identity} commit -m {shlex.quote(message)}"
            )

        parts: list[str] = ["git", *self.IDENTITY, args.sub]
        if args.args:
            parts.append(shlex.join(args.args))
        return " ".join(parts)
