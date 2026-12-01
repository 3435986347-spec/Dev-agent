"""阶段 2：设计。产出 design.json（机器读）+ design.md（人读）。"""

from __future__ import annotations

import json

from devagent.core.context import RunContext
from devagent.core.phases.common import render_design_md, repo_map_for
from devagent.core.types import EventKind, GuardResult, Phase, PhaseOutcome, RunState
from devagent.roles.schemas import DesignDoc


class DesignPhase:
    phase = Phase.DESIGN

    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx

    async def can_enter(self, state: RunState) -> GuardResult:
        if not self.ctx.store.artifact_exists("spec.md"):
            return GuardResult(ok=False, reason="缺少 spec.md，无法进入设计")
        return GuardResult(ok=True)

    async def run(self, state: RunState) -> PhaseOutcome:
        step = self.ctx.begin_step(state)
        brief = (
            f"## 规格\n\n{self.ctx.read_artifact('spec.md')}\n\n"
            f"## 工作区现状\n\n{repo_map_for(self.ctx)}\n\n"
            "请给出设计与测试计划。模块 2-6 个，每个模块必须有文件落点。"
        )
        messages = self.ctx.roles.messages("architect", brief)
        design = await self.ctx.llm.structured(
            messages,
            DesignDoc,
            role="architect",
            task="技术设计与测试计划",
            phase=self.phase,
            step=step,
            max_tokens=20000,
        )

        self.ctx.write_artifact("design.json", design.model_dump_json(indent=2))
        self.ctx.write_artifact("design.md", render_design_md(design))
        self.ctx.emit(
            EventKind.DECISION,
            state,
            {
                "decision": "design_ready",
                "modules": [m.name for m in design.modules],
                "language": design.stack.language,
            },
        )
        if not state.language and design.stack.language:
            state.language = design.stack.language

        return PhaseOutcome(
            next_phase=Phase.PLAN,
            summary=f"设计完成：{len(design.modules)} 个模块，{len(design.interfaces)} 个接口",
            artifacts=["design.json", "design.md"],
        )

    async def is_complete(self, state: RunState) -> GuardResult:
        raw = self.ctx.read_artifact("design.json")
        if not raw:
            return GuardResult(ok=False, reason="design.json 未生成")
        try:
            design = DesignDoc.model_validate_json(raw)
        except Exception as exc:  # noqa: BLE001
            return GuardResult(ok=False, reason=f"design.json 不合法: {exc}")
        if len(design.modules) < 2:
            return GuardResult(ok=False, reason="模块数不足 2 个", hint="至少拆出两个职责单元")
        return GuardResult(ok=True)


def load_design(ctx: RunContext) -> DesignDoc | None:
    raw = ctx.read_artifact("design.json")
    if not raw:
        return None
    try:
        return DesignDoc.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValueError):
        return None
