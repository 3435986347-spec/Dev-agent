"""阶段 5：验证。真跑 build / test / lint，产出可判定的 verify.json。

这里不做"我觉得应该能过"的判断。所有结论都来自命令退出码。
"""

from __future__ import annotations

import json

from devagent.core.budget import ErrorSigner
from devagent.core.context import RunContext
from devagent.core.phases.common import tail
from devagent.core.types import (
    EventKind,
    Failure,
    GuardResult,
    Phase,
    PhaseOutcome,
    RunState,
)

SUITES: tuple[str, ...] = ("build", "test", "lint")


class VerifyPhase:
    phase = Phase.VERIFY

    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx
        self.signer = ErrorSigner()

    async def can_enter(self, state: RunState) -> GuardResult:
        if not state.plan:
            return GuardResult(ok=False, reason="没有任务计划，无从验证")
        return GuardResult(ok=True)

    async def run(self, state: RunState) -> PhaseOutcome:
        step = self.ctx.begin_step(state)
        tool_ctx = self.ctx.tool_ctx()
        commands: list[str] = []
        failures: list[Failure] = []
        simulated = False

        for suite in SUITES:
            result = await self.ctx.tools.call(
                "test_run", {"suite": suite}, tool_ctx, phase=self.phase, step=step
            )
            commands.append(f"test_run:{suite}")
            simulated = simulated or result.simulated
            if result.ok:
                continue

            output = result.stderr or result.stdout or result.summary
            failure = Failure(
                name=suite,
                command=f"test_run:{suite}",
                exit_code=result.exit_code,
                signature=self.signer.signature(result.stdout, result.stderr, result.exit_code),
                output_tail=tail(output),
            )
            failures.append(failure)
            attempts = self.signer.record(state, failure.signature)
            self.ctx.emit(
                EventKind.ERROR,
                state,
                {
                    "where": f"verify:{suite}",
                    "signature": failure.signature,
                    "attempts": attempts,
                },
            )
            if suite == "build":
                break  # 构建不过，跑测试没有意义

        payload = {
            "commands": commands,
            "failures": [f.model_dump() for f in failures],
            "simulated": simulated,
        }
        self.ctx.write_artifact("verify.json", json.dumps(payload, ensure_ascii=False, indent=2))
        self.ctx.emit(
            EventKind.DECISION,
            state,
            {
                "decision": "verify_done",
                "failures": [f.name for f in failures],
                "simulated": simulated,
            },
        )

        if failures:
            return PhaseOutcome(
                next_phase=Phase.FIX,
                summary=f"验证失败：{', '.join(f.name for f in failures)}",
                artifacts=["verify.json"],
            )
        return PhaseOutcome(
            next_phase=Phase.REVIEW,
            summary="验证通过（build/test/lint 全部退出码 0）"
            + ("，但为 dry-run 模拟结果" if simulated else ""),
            artifacts=["verify.json"],
        )

    async def is_complete(self, state: RunState) -> GuardResult:
        raw = self.ctx.read_artifact("verify.json")
        if not raw:
            return GuardResult(ok=False, reason="verify.json 未生成")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return GuardResult(ok=False, reason="verify.json 不是合法 JSON")
        if "failures" not in payload:
            return GuardResult(ok=False, reason="verify.json 缺少 failures 字段")
        return GuardResult(ok=True)


def load_failures(ctx: RunContext) -> list[Failure]:
    raw = ctx.read_artifact("verify.json")
    if not raw:
        return []
    try:
        payload = json.loads(raw)
        return [Failure.model_validate(item) for item in payload.get("failures", [])]
    except (json.JSONDecodeError, ValueError):
        return []
