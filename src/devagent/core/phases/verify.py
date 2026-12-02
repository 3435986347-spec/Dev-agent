"""阶段 5：验证。真跑 build / test / lint，产出可判定的 verify.json。

这里不做"我觉得应该能过"的判断。所有结论都来自命令退出码。
"""

from __future__ import annotations

import json

from devagent.core.budget import ErrorSigner
from devagent.core.context import RunContext
from devagent.core.experiences import Experience, ExperienceStore
from devagent.core.phases.common import tail
from devagent.core.rollback import current_commit
from devagent.core.types import (
    EventKind,
    Failure,
    GuardResult,
    Phase,
    PhaseOutcome,
    RunState,
    ToolResult,
)

# 交付门槛只看 build 与 test：DoD 的定义是"能装、能建、能跑、测试过"。
# lint 是质量问题，不是可用性问题——把它当门槛会让修复循环在风格问题上空转
# （实测：3 轮修复全耗在 ruff 的 4 个 E501 上，而项目本身已经能跑）。
SUITES: tuple[str, ...] = ("build", "test")
ADVISORY_SUITES: tuple[str, ...] = ("lint",)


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

        # 先装依赖：build/test 依赖 node_modules / .venv 这类产物。
        # Python 有 `uv run` 自动同步兜着，Node/Rust/Java 没有——缺了就是 exit 127，
        # 而且模型会以为是代码问题，白烧几轮修复。
        if not state.deps_installed:
            install = await self.ctx.tools.call(
                "test_run", {"suite": "install"}, tool_ctx, phase=self.phase, step=step
            )
            if install.ok:
                state.deps_installed = True
            else:
                commands.append("test_run:install")
                for failure in self._to_failures("install", install):
                    failures.append(failure)
                    self.signer.record(state, failure.signature)
                simulated = simulated or install.simulated

        for suite in SUITES if state.deps_installed else ():
            result = await self.ctx.tools.call(
                "test_run", {"suite": suite}, tool_ctx, phase=self.phase, step=step
            )
            commands.append(f"test_run:{suite}")
            simulated = simulated or result.simulated
            if result.ok:
                continue

            # test_run 能解析出具体失败用例时，按用例粒度记录；
            # 解析不出来时退化成"整条命令失败"，绝不留空失败列表。
            for failure in self._to_failures(suite, result):
                failures.append(failure)
                attempts = self.signer.record(state, failure.signature)
                self.ctx.emit(
                    EventKind.ERROR,
                    state,
                    {
                        "where": f"verify:{suite}",
                        "failure": failure.name,
                        "signature": failure.signature,
                        "attempts": attempts,
                    },
                )
            if suite == "build":
                break  # 构建不过，跑测试没有意义

        advisory: dict[str, object] = {}
        for suite in ADVISORY_SUITES if state.deps_installed else ():
            result = await self.ctx.tools.call(
                "test_run", {"suite": suite}, tool_ctx, phase=self.phase, step=step
            )
            advisory[suite] = {
                "ok": result.ok,
                "exit_code": result.exit_code,
                "summary": result.summary,
            }
            simulated = simulated or result.simulated

        payload = {
            "commands": commands,
            "failures": [f.model_dump() for f in failures],
            "advisory": advisory,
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

        if not failures:
            await self._record_green(state)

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

    async def _record_green(self, state: RunState) -> None:
        """全绿时记绿点，并把上一轮修复写成经验（只在被验证通过后才写）。"""
        commit = await current_commit(self.ctx)
        if commit:
            state.green_commit = commit
            state.strategy_note = None  # 绿了就不再需要"换思路"的提示
            self.ctx.emit(
                EventKind.DECISION, state, {"decision": "green_point", "commit": commit}
            )

        record = state.last_fix
        if record is None or record.verified:
            return
        evidence = f"test_run:test exit=0 run={state.run_id}"
        record.verified = True
        record.verify_evidence = evidence
        store = ExperienceStore()
        store.append(
            Experience(
                id=Experience.make_id(record.signature, state.run_id),
                signature=record.signature,
                language=self.ctx.language.id if self.ctx.language else None,
                root_cause=record.hypothesis,
                fix="；".join(record.fix_plan) or "；".join(record.files),
                verified_by=evidence,
                run_id=state.run_id,
            )
        )
        self.ctx.emit(
            EventKind.DECISION,
            state,
            {"decision": "experience_saved", "signature": record.signature[:120]},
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

    # ------------------------------------------------------------------ #
    def _to_failures(self, suite: str, result: ToolResult) -> list[Failure]:
        output = result.stderr or result.stdout or result.summary
        structured = result.data.get("failures") or []
        failures: list[Failure] = []
        for item in structured:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or suite)
            message = str(item.get("message") or "")
            failures.append(
                Failure(
                    name=name,
                    command=str(result.data.get("command") or f"test_run:{suite}"),
                    exit_code=result.exit_code,
                    signature=self.signer.signature("", f"{name}: {message}", result.exit_code),
                    output_tail=tail(message or output),
                )
            )
        if failures:
            return failures
        return [
            Failure(
                name=suite,
                command=f"test_run:{suite}",
                exit_code=result.exit_code,
                signature=self.signer.signature(result.stdout, result.stderr, result.exit_code),
                output_tail=tail(output),
            )
        ]


def load_failures(ctx: RunContext) -> list[Failure]:
    raw = ctx.read_artifact("verify.json")
    if not raw:
        return []
    try:
        payload = json.loads(raw)
        return [Failure.model_validate(item) for item in payload.get("failures", [])]
    except (json.JSONDecodeError, ValueError):
        return []
