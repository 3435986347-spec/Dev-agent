"""阶段 7：审查。交付前最后一道关，专门盯"改测试骗通过"和桩代码。"""

from __future__ import annotations

from devagent.core import constraints as constraint_store
from devagent.core.context import RunContext
from devagent.core.phases.common import file_excerpts, repo_map_for, state_brief
from devagent.core.tasks import hash_protected
from devagent.core.types import EventKind, GuardResult, Phase, PhaseOutcome, RunState
from devagent.roles.schemas import ReviewReport


class ReviewPhase:
    phase = Phase.REVIEW
    # 审查最多重开 3 轮。超过就说明"模型改不动了"，继续烧预算没有意义。
    MAX_REVIEW_ROUNDS = 3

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
            f"{self._constraint_block()}"
            f"## 仓库地图\n\n{repo_map_for(self.ctx)}\n\n"
            f"{self._protected_status(state)}"
            "## 本次改动（相对任务初始状态）\n\n"
            f"{file_excerpts(self.ctx, changed, per_file=3000)}\n\n"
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

        state.review_rounds += 1

        if report.verdict == "fail":
            self._write_findings(report)

            # 如果唯一的违规是"受保护文件被改"，系统自己回滚比让模型再猜一轮更可靠。
            # 实测：模型为了补覆盖率擅自改了 tests/，审查连判 17 轮 fail，
            # 每轮都把任务重开一遍，最后烧到步数预算耗尽。
            reverted = await self._revert_protected(state)
            if reverted:
                self.ctx.emit(
                    EventKind.DECISION,
                    state,
                    {"decision": "protected_files_reverted", "files": reverted},
                )
                return PhaseOutcome(
                    next_phase=Phase.VERIFY,
                    summary=f"受保护文件被改动，已回滚 {len(reverted)} 个文件并重新验证",
                    artifacts=["review.json", "review_findings.md"],
                    progress=True,
                )

            if state.review_rounds > self.MAX_REVIEW_ROUNDS:
                # 不再无限重开：把这一轮记为"没有推进"，由状态机的失败计数收口到 BLOCKED
                return PhaseOutcome(
                    next_phase=Phase.IMPLEMENT,
                    summary=(
                        f"审查已连续 {state.review_rounds} 轮未通过，停止重开"
                        f"（最后一条 blocker：{report.blockers[0].issue[:80]}）"
                    ),
                    progress=False,
                )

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
            report = ReviewReport.model_validate_json(raw)
        except Exception as exc:  # noqa: BLE001
            return GuardResult(ok=False, reason=f"review.json 不合法: {exc}")
        if report.verdict == "fail" and state.review_rounds > self.MAX_REVIEW_ROUNDS:
            last = report.blockers[0].issue[:100] if report.blockers else "无"
            return GuardResult(
                ok=False,
                reason=(
                    f"审查连续 {state.review_rounds} 轮未通过，已停止重开；"
                    f"最后一条 blocker：{last}"
                ),
                hint="人工确认 blocker 是否成立，或调整任务规格后重跑",
            )
        return GuardResult(ok=True)

    # ------------------------------------------------------------------ #
    async def _changed_files(self, state: RunState) -> list[str]:
        """取"本次运行改过的文件"：基线（任务初始）→ HEAD。

        为什么不用 green_commit：绿点通常就是 HEAD，diff 为空，于是会退回"计划涉及的文件"，
        而审查器会把那份列表当成"变更"，进而误判"预置测试被改动"（实测发生过，
        连续 7 轮判 fail，全部是幻觉）。
        """
        base = state.baseline_commit or state.green_commit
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
        # 没有基线（绿地任务且尚未提交）时，退回计划文件仅用于给出上下文，
        # 但下面的 _protected_status 会明确告诉审查器"这些不是变更"
        planned: list[str] = []
        for task in state.plan:
            planned.extend(path for path in task.files if path not in planned)
        return planned[:6]

    def _constraint_block(self) -> str:
        text = constraint_store.block(self.ctx)
        if not text:
            return ""
        return (
            text
            + "逐条核对上面的约束：**只有硬约束**被违反才报 `blocker`，"
            "并在 issue 里写明约束 id；软约束违反报 `minor`。\n\n"
        )

    def _protected_status(self, state: RunState) -> str:
        """把"预置文件有没有被改"这件事由系统算好告诉审查器。

        这是确定性事实（哈希比对），不该让模型从文件列表里推断——它推断错过，
        而且错得很自信（把基线里本来就有的用例说成"新增"）。
        """
        if not state.protected_hashes:
            return "## 受保护文件校验\n\n本任务没有预置的受保护文件，这一项不适用。\n\n"
        current = hash_protected(
            self.ctx.workspace, state.protected_paths or sorted(state.protected_hashes)
        )
        changed = sorted(
            {path for path, _ in set(state.protected_hashes.items()) ^ set(current.items())}
        )
        if not changed:
            names = "、".join(sorted(state.protected_hashes))
            return (
                "## 受保护文件校验（系统比对 sha256，结论确定）\n\n"
                f"**通过**：{names} 与任务初始状态完全一致，没有新增/修改/删除。\n"
                "不要把这一项再报为问题。\n\n"
            )
        return (
            "## 受保护文件校验（系统比对 sha256，结论确定）\n\n"
            f"**不通过**：{', '.join(changed)} 与任务初始状态不一致。\n\n"
        )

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
            "注意：\"预置测试被改动\"这一类必须以「受保护文件校验」小节为准——"
            "那一节是系统做哈希比对得出的确定结论，不要凭文件列表推断。\n"
        )
        return "\n".join(lines) + "\n"

    async def _revert_protected(self, state: RunState) -> list[str]:
        """把被改动的受保护文件回滚到基线提交。返回被回滚的文件。"""
        if not state.protected_hashes or not state.baseline_commit:
            return []
        current = hash_protected(
            self.ctx.workspace, state.protected_paths or sorted(state.protected_hashes)
        )
        changed = sorted(
            {path for path, _ in set(state.protected_hashes.items()) ^ set(current.items())}
        )
        if not changed:
            return []

        result = await self.ctx.tools.call(
            "git",
            {"sub": "checkout", "args": [state.baseline_commit, "--", *changed]},
            self.ctx.tool_ctx(),
            phase=self.phase,
            step=state.step,
        )
        if not result.ok:
            self.ctx.emit(
                EventKind.ERROR,
                state,
                {"where": "revert_protected", "error": result.summary},
            )
            return []

        after = hash_protected(
            self.ctx.workspace, state.protected_paths or sorted(state.protected_hashes)
        )
        return changed if after == state.protected_hashes else []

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
