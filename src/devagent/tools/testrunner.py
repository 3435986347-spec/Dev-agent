"""测试/构建运行器：命令来自语言配置，不接受模型自由拼命令。

这是"语言即数据"的落点：`suite` → 语言配置里的 `Cmd`，核心代码不知道
Python 用 pytest、Java 用 mvn。

失败解析优先认 pytest 的 `FAILED path::test - msg`，解析不出来时退化成
"整条命令失败"，但一定会给出**非空**的失败列表 —— 空失败列表 + 非零退出码
会让修复循环误以为一切正常。
"""

from __future__ import annotations

import re
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from devagent.core.types import Danger, ToolCode, ToolResult
from devagent.sandbox.base import SandboxError
from devagent.tools.base import BaseTool, ToolContext

Suite = Literal["init", "install", "build", "test", "lint", "format", "run"]

_PYTEST_FAILED = re.compile(r"^FAILED\s+(\S+)(?:\s+-\s+(.*))?$")
_PYTEST_ERROR = re.compile(r"^ERROR\s+(\S+)(?:\s+-\s+(.*))?$")
_ERROR_HINT = re.compile(r"(Error|Exception|error:|assert|FAILED|panic)", re.IGNORECASE)


class TestRunArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suite: Suite = Field(description="要运行的套件，命令取自语言配置")
    extra_args: str = Field(default="", description="附加参数，例如 -k test_add")
    command: str | None = Field(
        default=None, description="显式命令；提供时优先于语言配置（用于未识别语言的场景）"
    )


class TestRun(BaseTool):
    name: ClassVar[str] = "test_run"
    description: ClassVar[str] = (
        "按语言配置运行 init/install/build/test/lint/format/run。"
        "失败时返回结构化 failures（pytest 能解析出具体用例名）"
    )
    Args = TestRunArgs
    timeout_s = 900.0
    danger = Danger.EXEC

    async def __call__(self, args: TestRunArgs, ctx: ToolContext) -> ToolResult:
        if ctx.sandbox is None:
            return self.fail(ToolCode.SANDBOX_ERROR, "沙箱未初始化")

        command, timeout_s, optional = self._resolve(args, ctx)
        if command is None:
            return self.fail(
                ToolCode.INVALID_ARGS,
                f"未识别项目语言，且没有为 suite={args.suite} 提供 command。"
                "请显式传 command，或在 languages/ 下补一份语言配置。",
            )

        try:
            result = await ctx.sandbox.exec(command, timeout_s=timeout_s)
        except SandboxError as exc:
            return self.fail(ToolCode.SANDBOX_ERROR, f"{args.suite} 执行失败: {exc}")

        if result.timed_out:
            return ToolResult(
                ok=False,
                code=ToolCode.TIMEOUT,
                summary=f"{args.suite} 超时（{timeout_s:.0f}s）",
                stdout=result.stdout,
                stderr=result.stderr,
                exit_code=result.exit_code,
                duration_ms=result.duration_ms,
                truncated=result.truncated,
                data={"suite": args.suite, "command": command, "failures": []},
            )

        failures = self._parse_failures(
            args.suite, result.exit_code, result.stdout, result.stderr
        )
        passed = result.exit_code == 0
        ok = passed or (optional and not result.timed_out)

        if passed:
            summary = f"{args.suite} 通过（{result.duration_ms}ms）"
        elif optional:
            summary = (
                f"{args.suite} 失败，但该命令标记为 optional，不阻塞"
                f"（退出码 {result.exit_code}）"
            )
        else:
            first = failures[0] if failures else {"name": args.suite, "message": ""}
            if first["name"] == args.suite:
                # 解析不出具体用例时，摘要直接给出首行错误，别让模型再问一次
                detail = (first.get("message") or "").splitlines()
                summary = f"{args.suite} 失败（退出码 {result.exit_code}）：{detail[0][:160]}"
            else:
                names = ", ".join(item["name"] for item in failures[:3])
                summary = f"{args.suite} 失败（退出码 {result.exit_code}）：{names}"

        return ToolResult(
            ok=ok,
            code=ToolCode.OK if passed else ToolCode.INTERNAL,
            summary=summary[:240],
            stdout=result.stdout,
            stderr=result.stderr,
            exit_code=result.exit_code,
            duration_ms=result.duration_ms,
            truncated=result.truncated,
            data={
                "suite": args.suite,
                "command": command,
                "failures": failures,
                "optional": optional,
            },
        )

    # ------------------------------------------------------------------ #
    def _resolve(
        self, args: TestRunArgs, ctx: ToolContext
    ) -> tuple[str | None, float, bool]:
        if args.command:
            return args.command, 600.0, False

        config = ctx.language
        if config is None:
            # run 开始时工作区是空的，语言检测必然失败；到这里才检测才有意义
            from devagent.lang.registry import LanguageRegistry

            config = LanguageRegistry.load().detect(ctx.workspace)
            ctx.language = config
        if config is None:
            return None, 0.0, False

        cmd = config.command_for(args.suite)
        if cmd is None:
            return None, 0.0, False

        command = cmd.cmd
        if args.extra_args:
            command = f"{command} {args.extra_args}"
        return command, float(cmd.timeout_s), cmd.optional

    @staticmethod
    def _parse_failures(
        suite: str, exit_code: int, stdout: str, stderr: str
    ) -> list[dict[str, str]]:
        if exit_code == 0:
            return []
        text = f"{stderr}\n{stdout}"
        found: dict[str, str] = {}
        for raw_line in text.splitlines():
            line = raw_line.strip()
            for pattern in (_PYTEST_FAILED, _PYTEST_ERROR):
                match = pattern.match(line)
                if match:
                    name = match.group(1)
                    found.setdefault(name, (match.group(2) or "").strip()[:300])
        if found:
            context = TestRun._error_context(text)
            return [
                {"name": name, "message": (message or context)}
                for name, message in found.items()
            ]

        hint = ""
        for line in text.splitlines():
            if _ERROR_HINT.search(line):
                hint = line.strip()[:300]
                break
        if exit_code == 127 and not hint:
            # 127 = command not found。多数情况是依赖没装，而不是代码写错
            hint = "命令不存在（exit 127）：依赖可能还没安装，先跑 install 套件"
        if not hint:
            # 解析不出结构化失败时，**必须**把输出尾部带上。
            # 实测教训：`go test ./...` 失败时输出是 "--- FAIL: ... / FAIL"，
            # 既没有 pytest 的 FAILED 行也不含 "Error"，于是这里只回了"退出码 1"。
            # 调试器连续两轮在零信息条件下盲改（go-cli-wordcount 任务白烧 2 轮）。
            hint = TestRun._tail(text) or f"退出码 {exit_code}（无输出）"
        return [{"name": suite, "message": hint}]

    @staticmethod
    def _tail(text: str, lines: int = 12, limit: int = 900) -> str:
        """取输出尾部若干非空行——失败原因通常在最后几行。"""
        picked = [line.rstrip() for line in text.splitlines() if line.strip()]
        return "\n".join(picked[-lines:])[:limit]

    @staticmethod
    def _error_context(text: str, limit: int = 800) -> str:
        """pytest 的 FAILED 行会把消息截断成 'ImportE...'，真正的原因在 E 行里。"""
        picked = [
            line.strip()
            for line in text.splitlines()
            if line.strip().startswith("E ") or "Error" in line
        ]
        return "\n".join(picked[:8])[:limit]

