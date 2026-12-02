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
# 各测试框架的"真正的失败行"长相不同：pytest 用 E 行，go 用 --- FAIL，
# vitest/jest 用 FAIL + AssertionError，maven 用 [ERROR]。
_FAILURE_LINE = re.compile(
    r"(AssertionError|^FAIL\b|^\s*FAIL\s|^-{2,}\s*FAIL|--- FAIL|^E\s|error TS\d+|"
    r"\[ERROR\]|Traceback \(most recent call last\)|expected .* (?:to be|but got))",
    re.IGNORECASE,
)

# 与代码无关的环境噪声：混进失败摘要会把"assert 0 == 3"淹掉（M8.3 实测）
_NOISE = re.compile(
    r"(warning: `--no-sync` has no effect|does not match the project environment path|"
    r"sysmond request failed|VIRTUAL_ENV=)",
    re.IGNORECASE,
)


def strip_noise(text: str) -> str:
    """去掉 uv/macOS 的环境警告行。只影响可读性，不改变退出码与判定。"""
    return "\n".join(line for line in text.splitlines() if not _NOISE.search(line))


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
                names = ", ".join(item["name"] for item in failures[:2])
                more = f"（另有 {len(failures) - 2} 个）" if len(failures) > 2 else ""
                message = (failures[0].get("message") or "").strip().splitlines()
                hint = f"；{message[0][:120]}" if message else ""
                summary = (
                    f"{args.suite} 失败（退出码 {result.exit_code}）：{names}{more}{hint}"
                )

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
        text = strip_noise(f"{stderr}\n{stdout}")
        found: dict[str, str] = {}
        for raw_line in text.splitlines():
            line = raw_line.strip()
            for pattern in (_PYTEST_FAILED, _PYTEST_ERROR):
                match = pattern.match(line)
                if match:
                    name = match.group(1)
                    found.setdefault(name, (match.group(2) or "").strip()[:300])
        if found:
            context = TestRun._failure_excerpt(text)
            return [
                {"name": name, "message": (message or context)}
                for name, message in found.items()
            ]

        # 解析不出结构化失败时，必须给出"能直接定位"的片段。
        # 只取第一行不够：vitest 的 AssertionError 只是现象，位置信息在下一行；
        # 只取尾部也不够：尾部往往是汇总。_failure_excerpt 两者都带。
        excerpt = TestRun._failure_excerpt(text)
        if exit_code == 127 and not excerpt:
            # 127 = command not found。多数情况是依赖没装，而不是代码写错
            excerpt = "命令不存在（exit 127）：依赖可能还没安装，先跑 install 套件"
        return [{"name": suite, "message": excerpt or f"退出码 {exit_code}（无输出）"}]

    @staticmethod
    def _failure_excerpt(text: str, limit: int = 1400) -> str:
        """从输出里挑出"能直接定位问题"的行。

        只取尾部是不行的：vitest 的失败详情在输出中段，尾部 12 行全是
        "Test Files 1 failed / Tests 7 failed" 这类汇总，调试器看了等于没看
        （实测因此连续 3 轮给出"package.json 不是合法 JSON""src 不存在"等错误猜测）。
        所以：先抓失败行，再补尾部几行作为上下文。
        """
        lines = [line.rstrip() for line in text.splitlines() if line.strip()]
        if not lines:
            return ""
        hits = [line.strip() for line in lines if _FAILURE_LINE.search(line)]
        tail = lines[-4:]
        chunks: list[str] = []
        if hits:
            chunks.extend(hits[:10])
            chunks.append("…")
        chunks.extend(tail)
        return "\n".join(chunks)[:limit]

