"""阶段 8：交付。补 README、做 DoD 校验，写 dod.json。

注意：**交付报告不在这里写**。报告描述整次运行，只有到终态才知道最终 status，
所以由 `core/report.py` 在状态机收尾时生成。

dry-run 下 DoD 记为 `None`（未验证），绝不写成 True —— 报告里必须能一眼看出
"这次没真跑过构建和测试"。
"""

from __future__ import annotations

import json

from devagent.core.context import RunContext
from devagent.core.types import EventKind, GuardResult, Phase, PhaseOutcome, RunState
from devagent.roles.schemas import ReadmeDoc


class DeliverPhase:
    phase = Phase.DELIVER

    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx

    async def can_enter(self, state: RunState) -> GuardResult:
        if not self.ctx.store.artifact_exists("review.json"):
            return GuardResult(ok=False, reason="缺少 review.json，无法交付")
        return GuardResult(ok=True)

    async def run(self, state: RunState) -> PhaseOutcome:
        await self._ensure_readme(state)
        dod = await self._check_dod(state)
        state.dod = dod
        self.ctx.write_artifact("dod.json", json.dumps(dod, ensure_ascii=False, indent=2))
        self.ctx.emit(EventKind.DECISION, state, {"decision": "dod_checked", "dod": dod})
        return PhaseOutcome(
            next_phase=Phase.DONE,
            summary="交付完成：README 就绪，DoD 已计算",
            artifacts=["dod.json"],
        )

    async def is_complete(self, state: RunState) -> GuardResult:
        if not state.dod:
            return GuardResult(ok=False, reason="DoD 未计算")
        values = list(state.dod.values())
        if all(value is True for value in values):
            return GuardResult(ok=True)
        if self.ctx.dry_run and not any(value is False for value in values):
            # dry-run：None 表示未验证，允许通过但报告会明确标注
            return GuardResult(ok=True)
        failed = [key for key, value in state.dod.items() if value is False]
        return GuardResult(ok=False, reason=f"DoD 未通过: {failed}")

    # ------------------------------------------------------------------ #
    async def _ensure_readme(self, state: RunState) -> None:
        readme = self.ctx.workspace / "README.md"
        if readme.exists():
            return
        step = self.ctx.begin_step(state)
        brief = (
            f"## 规格\n\n{self.ctx.read_artifact('spec.md')}\n\n"
            f"## 设计\n\n{self.ctx.read_artifact('design.md')}\n\n"
            "请写一份 README：必须包含「安装」「运行」「测试」三节，命令要与项目实际一致。"
        )
        doc = await self.ctx.llm.structured(
            self.ctx.roles.messages("coder", brief),
            ReadmeDoc,
            role="coder",
            task="编写 README",
            phase=self.phase,
            step=step,
        )
        content = f"# {doc.title}\n\n{doc.body.strip()}\n"
        result = await self.ctx.tools.call(
            "fs_write",
            {"path": "README.md", "content": content},
            self.ctx.tool_ctx(),
            phase=self.phase,
            step=step,
        )
        if not result.ok:
            self.ctx.emit(
                EventKind.ERROR, state, {"where": "readme", "error": result.summary}
            )

    async def _check_dod(self, state: RunState) -> dict[str, bool | None]:
        readme_ok = (self.ctx.workspace / "README.md").exists()
        if self.ctx.dry_run:
            return {
                "install": None,
                "build": None,
                "test": None,
                "run": None,
                "readme": readme_ok,
            }
        dod: dict[str, bool | None] = {}
        for key, suite in (("install", "install"), ("build", "build"), ("test", "test")):
            step = self.ctx.begin_step(state)
            result = await self.ctx.tools.call(
                "test_run", {"suite": suite}, self.ctx.tool_ctx(), phase=self.phase, step=step
            )
            dod[key] = result.ok
        dod["run"] = None  # dev_server 健康检查在 M3 接入
        dod["readme"] = readme_ok
        return dod
