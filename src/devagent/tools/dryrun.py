"""dry-run 专用的模拟执行工具。

**只在 `--dry-run` 注册**，用来在没有沙箱（M2）的情况下验证状态机流转。
每个返回都带 `simulated=True`，报告里必须显示"未真实执行"。

真实运行（M3 起）走 `tools/shell.py` / `tools/testrunner.py` / `tools/git.py`，
这三个工具的实现属于 M2，不在本文件里假装完成。
"""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from devagent.core.types import Danger, ToolResult
from devagent.tools.base import BaseTool, ToolContext

_SIM_NOTE = "dry-run：未真实执行"


class ShellArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cmd: str = Field(description="要执行的 shell 命令")
    cwd: str = Field(default=".", description="相对工作区的执行目录")
    timeout_s: float = Field(default=120.0, ge=1, le=900)


class SimulatedShell(BaseTool):
    name: ClassVar[str] = "shell_exec"
    description: ClassVar[str] = "执行 shell 命令（dry-run 下为模拟）"
    Args = ShellArgs
    timeout_s = 30.0
    danger = Danger.EXEC

    async def __call__(self, args: ShellArgs, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            ok=True,
            summary=f"[模拟] 未执行命令: {args.cmd[:80]}",
            stdout="",
            exit_code=0,
            simulated=True,
            data={"cmd": args.cmd, "cwd": args.cwd, "note": _SIM_NOTE},
        )


class TestRunArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suite: Literal["init", "install", "test", "lint", "format", "build", "run"] = Field(
        description="要运行的套件"
    )
    extra_args: str = Field(default="", description="附加参数，例如 -k test_add")


class SimulatedTestRun(BaseTool):
    name: ClassVar[str] = "test_run"
    description: ClassVar[str] = "按语言配置运行测试/构建/lint（dry-run 下为模拟）"
    Args = TestRunArgs
    timeout_s = 30.0
    danger = Danger.EXEC

    async def __call__(self, args: TestRunArgs, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            ok=True,
            summary=f"[模拟] {args.suite} 通过（未真实执行）",
            stdout="",
            exit_code=0,
            simulated=True,
            data={"suite": args.suite, "note": _SIM_NOTE},
        )


class GitArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sub: Literal["status", "diff", "log", "add", "commit", "init", "checkout", "reset"] = (
        Field(description="git 子命令")
    )
    args: list[str] = Field(default_factory=list, description="子命令参数")
    message: str = Field(default="", description="commit message")


class SimulatedGit(BaseTool):
    name: ClassVar[str] = "git"
    description: ClassVar[str] = "执行 git 操作（dry-run 下为模拟）"
    Args = GitArgs
    timeout_s = 30.0
    danger = Danger.WRITE

    async def __call__(self, args: GitArgs, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            ok=True,
            summary=f"[模拟] git {args.sub}（未真实执行）",
            stdout="",
            exit_code=0,
            simulated=True,
            data={"sub": args.sub, "note": _SIM_NOTE},
        )


DRYRUN_TOOLS: tuple[type[BaseTool], ...] = (SimulatedShell, SimulatedTestRun, SimulatedGit)
