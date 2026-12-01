"""阶段 7：审查。交付前最后一道关，专门盯"改测试骗通过"和桩代码。"""

from __future__ import annotations

from devagent.core.context import RunContext
from devagent.core.phases.common import file_excerpts, repo_map_for, state_brief
from devagent.core.types import EventKind, GuardResult, Phase, PhaseOutcome, RunState
from devagent.roles.schemas import ReviewReport


class ReviewPhase:
    phase = Phase.REVIEW

    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx

    async def can_enter(self, state: RunState) -> GuardResult:
        if not self.ctx.store.artifact_exists("verify.json"):
            return GuardResult(ok=False, reason="缺少 verify.json，无法审查")
        return GuardResult(ok=True)

    async def run(self, state: RunState) -> PhaseOutcome:
        step = self.ctx.begin_step(state)
        # 上一轮的结论要在覆盖前读出来：否则审查器看不到"上一轮报了什么"，
        # 只能对着同一份输入再判一次（实测会连续 3 轮给出同样的 fail）。
        previous = self._previous_findings()
        changed = await self._changed_files(state)
        brief = (
            f"## 规格\n\n{self.ctx.read_artifact('spec.md')}\n\n"
            f"## 设计\n\n{self.ctx.read_artifact('design.md')}\n\n"
            f"## 验证结果\n\n{self.ctx.read_artifact('verify.json')}\n\n"
            f"## 任务状态\n\n{state_brief(state)}\n\n"
            f"## 仓库地图\n\n{repo_map_for(self.ctx)}\n\n"
            f"## 变更文件内容（相对上一个绿点）\n\n{file_excerpts(self.ctx, changed)}\n\n"
            f"{previous}"
            "请按审查清单逐项检查，重点看：功能是否真的实现、测试是否被改动、"
            "有没有 TODO/桩代码、错误路径是否处理。"
        )
        report = await self.ctx.llm.structured(
            self.ctx.roles.messages("reviewer", brief),
            ReviewReport,
            role="reviewer",
            task="代码审查",
            phase=self.phase,
            step=step,
        )
        self.ctx.write_artifact("review.json", report.model_dump_json(indent=2))
        self.ctx.emit(
            EventKind.DECISION,
            state,
            {
                "decision": "review_done",
                "verdict": report.verdict,
                "blockers": len(report.blockers),
            },
        )

        if report.verdict == "fail":
            self._write_findings(report)
            reopened = self._reopen_tasks(state)
            return PhaseOutcome(
                next_phase=Phase.IMPLEMENT,
                summary=f"审查不通过（{len(report.blockers)} 个 blocker），"
                f"回到实现阶段重做 {len(reopened)} 个任务",
                artifacts=["review.json", "review_findings.md"],
                progress=True,
            )

        return PhaseOutcome(
            next_phase=Phase.DELIVER,
            summary=f"审查通过：{report.verdict}（{len(report.findings)} 条意见）",
            artifacts=["review.json"],
        )

    async def is_complete(self, state: RunState) -> GuardResult:
        raw = self.ctx.read_artifact("review.json")
        if not raw:
            return GuardResult(ok=False, reason="review.json 未生成")
        try:
            ReviewReport.model_validate_json(raw)
        except Exception as exc:  # noqa: BLE001
            return GuardResult(ok=False, reason=f"review.json 不合法: {exc}")
        return GuardResult(ok=True)

    # ------------------------------------------------------------------ #
    async def _changed_files(self, state: RunState) -> list[str]:
        """取相对上一个绿点变更的文件列表；拿不到就退回计划里声明过的文件。"""
        base = state.green_commit
        if base:
            result = await self.ctx.tools.call(
                "git",
                {"sub": "diff", "args": ["--name-only", base, "HEAD"]},
                self.ctx.tool_ctx(),
                phase=self.phase,
                step=state.step,
            )
            if result.ok:
                changed = [
                    line.strip()
                    for line in result.stdout.splitlines()
                    if line.strip() and not line.startswith("DevAgent-Run:")
                ]
                if changed:
                    return changed[:6]
        planned: list[str] = []
        for task in state.plan:
            planned.extend(path for path in task.files if path not in planned)
        return planned[:6]

    def _previous_findings(self) -> str:
        """把上一轮 blocker 交给审查器，避免"同一份输入重复判 fail"。"""
        raw = self.ctx.read_artifact("review.json")
        if not raw:
            return ""
        try:
            report = ReviewReport.model_validate_json(raw)
        except ValueError:
            return ""
        if report.verdict != "fail" or not report.blockers:
            return ""
        lines = ["## 上一轮审查意见（先逐条确认是否已修复）\n"]
        for item in report.blockers:
            location = item.file + (f":{item.line}" if item.line else "")
            lines.append(f"- [{location}] {item.issue}")
        lines.append(
            "\n如果某条已经在代码里修好，**不要再报**；仍然存在才继续报，并给出当前文件与行号。\n"
        )
        return "\n".join(lines) + "\n"

    def _write_findings(self, report: ReviewReport) -> None:
        lines = [f"# 审查意见（verdict={report.verdict}）\n", f"{report.summary}\n"]
        for item in report.findings:
            location = item.file + (f":{item.line}" if item.line else "")
            lines.append(
                f"## [{item.severity}] {location}\n\n"
                f"- 问题：{item.issue}\n- 建议：{item.suggestion or '（无）'}\n"
            )
        self.ctx.write_artifact("review_findings.md", "\n".join(lines))

    def _reopen_tasks(self, state: RunState) -> list[str]:
        """把与 blocker 相关的任务重新打开；没有匹配就全部重开。"""
        raw = self.ctx.read_artifact("review.json")
        try:
            report = ReviewReport.model_validate_json(raw)
        except Exception:  # noqa: BLE001
            report = None
        touched: set[str] = set()
        if report is not None:
            files = {f.file for f in report.blockers if f.file}
            for task in state.plan:
                if files & set(task.files):
                    touched.add(task.id)
        reopened: list[str] = []
        for task in state.plan:
            if (not touched or task.id in touched) and task.status == "done":
                task.status = "pending"
                reopened.append(task.id)
        state.fix_round = 0
        return reopened
