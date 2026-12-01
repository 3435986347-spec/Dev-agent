"""阶段 1：澄清。把自然语言需求变成 spec.md。"""

from __future__ import annotations

import inspect

from devagent.core.context import RunContext
from devagent.core.phases.common import render_spec_md
from devagent.core.types import (
    EventKind,
    GuardResult,
    Phase,
    PhaseOutcome,
    Question,
    RunState,
)
from devagent.roles.schemas import ClarifyResult

SPEC_SECTIONS = ("## 目标", "## 范围", "## 验收标准", "## 假设")


class ClarifyPhase:
    phase = Phase.CLARIFY

    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx

    async def can_enter(self, state: RunState) -> GuardResult:
        if not state.requirement.strip():
            return GuardResult(ok=False, reason="需求为空，无法开始")
        return GuardResult(ok=True)

    async def run(self, state: RunState) -> PhaseOutcome:
        step = self.ctx.begin_step(state)
        brief = (
            f"## 用户需求\n\n{state.requirement.strip()}\n\n"
            f"## 约束\n\n"
            f"- 目标语言：{state.language or '未指定（由设计阶段决定）'}\n"
            f"- 运行模式：{state.mode.value}\n"
            f"- 提问上限：3 个，且只问会导致返工的问题\n"
        )
        messages = self.ctx.roles.messages("clarifier", brief)
        result = await self.ctx.llm.structured(
            messages,
            ClarifyResult,
            role="clarifier",
            task="需求澄清与规格化",
            phase=self.phase,
            step=step,
        )

        questions = [
            Question(
                id=item.id or f"Q{index + 1}",
                text=item.text,
                options=item.options,
            )
            for index, item in enumerate(result.questions[:3])
        ]
        assumptions = list(result.spec.assumptions)

        if questions and self.ctx.interactive and self.ctx.asker is not None:
            for question in questions:
                self.ctx.emit(
                    EventKind.HUMAN_QUESTION, state, {"question": question.text}
                )
                # asker 可以是同步函数（CLI 的 input），也可以是协程（Web UI 等用户回答）。
                # 后者必须 await，否则会阻塞整个事件循环，页面就收不到后续事件了。
                answer = self.ctx.asker(question.text)
                if inspect.isawaitable(answer):
                    answer = await answer
                answer = str(answer)
                question.answered = True
                question.answer = answer
                assumptions.append(f"{question.text} → {answer}")
                self.ctx.emit(
                    EventKind.HUMAN_ANSWER, state, {"question": question.text, "answer": answer}
                )
        else:
            for question in questions:
                question.converted_to_assumption = True
                assumptions.append(f"{question.text}（未确认，按默认方案处理）")
                self.ctx.emit(
                    EventKind.DECISION,
                    state,
                    {"decision": "question_to_assumption", "question": question.text},
                )

        state.open_questions = questions
        spec = result.spec.model_copy(update={"assumptions": assumptions})
        self.ctx.write_artifact("spec.md", render_spec_md(spec, state.requirement))
        self.ctx.emit(
            EventKind.DECISION,
            state,
            {
                "decision": "spec_ready",
                "goal": spec.goal,
                "questions": len(questions),
                "assumptions": len(assumptions),
            },
        )
        return PhaseOutcome(
            next_phase=Phase.DESIGN,
            summary=(
                f"规格已生成：{spec.goal}"
                f"（{len(questions)} 个问题，{len(assumptions)} 条假设）"
            ),
            artifacts=["spec.md"],
        )

    async def is_complete(self, state: RunState) -> GuardResult:
        text = self.ctx.read_artifact("spec.md")
        if not text:
            return GuardResult(ok=False, reason="spec.md 未生成")
        missing = [section for section in SPEC_SECTIONS if section not in text]
        if missing:
            return GuardResult(
                ok=False,
                reason=f"spec.md 缺少小节: {missing}",
                hint="补齐 目标/范围/验收标准/假设 四节",
            )
        return GuardResult(ok=True)
