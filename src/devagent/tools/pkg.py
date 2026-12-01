"""包管理工具：只允许声明过的 manager，命令模板写死，不接受任意拼接。

为什么不让模型自己写 `pip install xxx`：
- 任意 URL 安装是供应链入口；
- 不同 manager 的"锁版本安装"语义不同（`npm ci` vs `npm install`），
  写死模板才能保证可复现。
"""

from __future__ import annotations

import shlex
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from devagent.core.types import Danger, ToolCode, ToolResult
from devagent.sandbox.base import SandboxError
from devagent.tools.base import BaseTool, ToolContext

Action = Literal["install", "add", "remove", "sync"]

# manager -> action -> 命令模板；{specs} 会被 shlex 转义后填入
TEMPLATES: dict[str, dict[str, str]] = {
    "uv": {
        "install": "uv sync",
        "sync": "uv sync",
        "add": "uv add {specs}",
        "remove": "uv remove {specs}",
    },
    "pip": {
        "install": "python -m pip install -r requirements.txt",
        "add": "python -m pip install {specs}",
        "remove": "python -m pip uninstall -y {specs}",
    },
    "npm": {
        "install": "npm ci --no-audit --no-fund",
        "sync": "npm ci --no-audit --no-fund",
        "add": "npm install --no-audit --no-fund {specs}",
        "remove": "npm uninstall {specs}",
    },
    "pnpm": {
        "install": "pnpm install --frozen-lockfile",
        "add": "pnpm add {specs}",
        "remove": "pnpm remove {specs}",
    },
    "yarn": {
        "install": "yarn install --frozen-lockfile",
        "add": "yarn add {specs}",
        "remove": "yarn remove {specs}",
    },
    "mvn": {
        "install": "mvn -q -B -DskipTests install",
        "add": "",
    },
    "gradle": {
        "install": "gradle build -x test --quiet",
        "add": "",
    },
    "go": {
        "install": "go mod download",
        "add": "go get {specs}",
        "remove": "go mod tidy",
    },
    "cargo": {
        "install": "cargo fetch",
        "add": "cargo add {specs}",
        "remove": "cargo rm {specs}",
    },
    "dotnet": {
        "install": "dotnet restore",
        "add": "dotnet add package {specs}",
        "remove": "dotnet remove package {specs}",
    },
}

MAX_PKG_TIMEOUT_S = 900.0


class PkgArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manager: str = Field(
        description="包管理器：uv / pip / npm / pnpm / yarn / mvn / go / cargo / dotnet"
    )
    action: Action = Field(default="install", description="install / add / remove / sync")
    specs: list[str] = Field(
        default_factory=list, description="包名列表（action=add/remove 时必填）"
    )
    timeout_s: float = Field(default=600.0, ge=1, le=MAX_PKG_TIMEOUT_S)


class PkgTool(BaseTool):
    name: ClassVar[str] = "pkg"
    description: ClassVar[str] = (
        "用指定的包管理器安装/移除依赖。命令模板固定，不支持任意 URL；"
        "优先使用 lockfile（uv sync / npm ci / --frozen-lockfile）"
    )
    Args = PkgArgs
    timeout_s = MAX_PKG_TIMEOUT_S
    danger = Danger.NETWORK

    async def __call__(self, args: PkgArgs, ctx: ToolContext) -> ToolResult:
        templates = TEMPLATES.get(args.manager)
        if templates is None:
            return self.fail(
                ToolCode.INVALID_ARGS,
                f"不支持的包管理器: {args.manager}（可用: {', '.join(sorted(TEMPLATES))}）",
            )
        template = templates.get(args.action, "")
        if not template:
            return self.fail(
                ToolCode.INVALID_ARGS, f"{args.manager} 不支持 action={args.action}"
            )
        if args.action in {"add", "remove"} and not args.specs:
            return self.fail(ToolCode.INVALID_ARGS, "action=add/remove 时必须给出 specs")
        for spec in args.specs:
            if "://" in spec or spec.startswith("git+"):
                return self.fail(
                    ToolCode.DENIED, f"不允许从 URL 安装依赖（供应链风险）: {spec}"
                )

        if ctx.sandbox is None:
            return self.fail(ToolCode.SANDBOX_ERROR, "沙箱未初始化")

        command = template.format(specs=shlex.join(args.specs))
        try:
            result = await ctx.sandbox.exec(command, timeout_s=args.timeout_s)
        except SandboxError as exc:
            return self.fail(ToolCode.SANDBOX_ERROR, f"依赖安装失败: {exc}")

        ok = result.exit_code == 0
        summary = (
            f"{args.manager} {args.action} 成功（{result.duration_ms}ms）"
            if ok
            else f"{args.manager} {args.action} 失败（退出码 {result.exit_code}）"
        )
        return ToolResult(
            ok=ok,
            code=ToolCode.OK if ok else ToolCode.INTERNAL,
            summary=summary,
            stdout=result.stdout,
            stderr=result.stderr,
            exit_code=result.exit_code,
            duration_ms=result.duration_ms,
            truncated=result.truncated,
            data={"command": command},
        )
