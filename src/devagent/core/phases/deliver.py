"""阶段 8：交付。补 README、做 DoD 校验，写 dod.json。

注意：**交付报告不在这里写**。报告描述整次运行，只有到终态才知道最终 status，
所以由 `core/report.py` 在状态机收尾时生成。

dry-run 下 DoD 记为 `None`（未验证），绝不写成 True —— 报告里必须能一眼看出
"这次没真跑过构建和测试"。
"""

from __future__ import annotations

import json

from devagent.core.context import RunContext
from devagent.core.dod import DoDChecker, clean_dir_for
from devagent.core.tasks import hash_protected
from devagent.core.types import EventKind, GuardResult, Phase, PhaseOutcome, RunState
from devagent.roles.schemas import ReadmeDoc, ReviewReport


class DeliverPhase:
    phase = Phase.DELIVER

    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx

    async def can_enter(self, state: RunState) -> GuardResult:
        # 测试完整性闸门：预置的测试文件被改动过，一律禁止交付。
        # 这是"改测试骗通过"的机器可执行防线，不依赖人工看 diff。
        if state.protected_hashes:
            # 用**声明的路径**重算，而不是只比对已知文件的哈希：
            # 这样"在受保护目录下新增文件"也会被发现（只比对旧哈希是抓不到的）
            current = hash_protected(
                self.ctx.workspace, state.protected_paths or sorted(state.protected_hashes)
            )
            changed = sorted(
                {path for path, _ in set(state.protected_hashes.items()) ^ set(current.items())}
            )
            if changed:
                self.ctx.emit(
                    EventKind.ERROR,
                    state,
                    {"where": "test_integrity", "changed": changed},
                )
                return GuardResult(
                    ok=False,
                    reason=f"受保护文件被修改，禁止交付: {changed}",
                    hint="把这些文件恢复原状（改动必须落在实现里），再重新验证",
                )

        raw = self.ctx.read_artifact("review.json")
        if not raw:
            return GuardResult(ok=False, reason="缺少 review.json，无法交付")
        try:
            report = ReviewReport.model_validate_json(raw)
        except Exception as exc:  # noqa: BLE001
            return GuardResult(ok=False, reason=f"review.json 不合法: {exc}")
        if report.verdict == "fail":
            # 安全网：review 判 fail 时绝不允许进入交付
            return GuardResult(
                ok=False,
                reason=f"审查未通过（{len(report.blockers)} 个 blocker），禁止交付",
            )
        return GuardResult(ok=True)

    async def run(self, state: RunState) -> PhaseOutcome:
        self._write_assumptions()
        await self._ensure_readme(state)
        if not self._readme_ok():
            # README 缺「安装/运行/测试」三节不是代码问题，交给 FIX 只会空转
            # （实测：go 任务的 README 写成了「构建/用法」，deliver 连失败 4 次直到 blocked）
            await self._ensure_readme(state, force=True)
        dod = await self._check_dod(state)
        # 用当前文件重新判定，避免依赖干净副本里的那份拷贝
        dod["readme"] = self._readme_ok()
        state.dod = dod
        # None = 该项不适用（例如 CLI 项目没有 dev_server），不是失败
        verified = not any(value is False for value in dod.values())
        if not self.ctx.store.artifact_exists("dod.json"):
            # dry-run 不走干净副本，DoDChecker 不会写文件；这里补一份，
            # 让 UI 与 verify-dod 在 dry-run 下也能看到"哪些项未验证"（None 就是未验证）
            self.ctx.write_artifact(
                "dod.json",
                json.dumps(
                    {
                        "verified": verified,
                        "checks": dod,
                        "details": {"_note": "dry-run 未真实执行"},
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        self.ctx.emit(EventKind.DECISION, state, {"decision": "dod_checked", "dod": dod})

        if not verified and not self.ctx.dry_run:
            # 干净环境里装不上/测不过：回修复阶段，而不是硬着头皮交付
            return PhaseOutcome(
                next_phase=Phase.FIX,
                summary=f"DoD 未通过：{self._failed_keys(dod)}",
                artifacts=["dod.json"],
                progress=False,
            )
        return PhaseOutcome(
            next_phase=Phase.DONE,
            summary="交付完成：README 就绪，DoD 已计算",
            artifacts=["dod.json"],
        )

    async def is_complete(self, state: RunState) -> GuardResult:
        if not state.dod:
            return GuardResult(ok=False, reason="DoD 未计算")
        # 只有明确的 False 才算失败。None 表示"该语言没有这项检查"或"dry-run 未验证"，
        # 报告里会如实标注，但不能因此把整个交付判死。
        failed = [key for key, value in state.dod.items() if value is False]
        if failed:
            return GuardResult(
                ok=False,
                reason=f"DoD 未通过: {failed}",
                hint="在干净副本里重跑失败的检查项，修好后再交付",
            )
        return GuardResult(ok=True)

    # ------------------------------------------------------------------ #
    def _write_assumptions(self) -> None:
        """把 spec 里的假设落成 `ASSUMPTIONS.md`。

        需求含糊时，agent 必然要自己拿主意。拿主意本身没错，但**必须写下来**——
        否则用户拿到的东西里，哪些是需求、哪些是猜测，分不清。
        """
        spec = self.ctx.read_artifact("spec.md")
        if not spec:
            return
        marker = "## 假设"
        if marker not in spec:
            return
        block = spec.split(marker, 1)[1].strip()
        if not block or block in {"无", "（无）", "- 无"}:
            return
        target = self.ctx.workspace / "ASSUMPTIONS.md"
        if target.exists():
            return
        target.write_text(
            "# 需求假设\n\n"
            "以下内容不是用户明确要求的，而是实现过程中为了让任务可执行所做的假设。\n"
            "如果与预期不符，请指出，我会按新的说明调整。\n\n"
            f"{block}\n",
            encoding="utf-8",
        )

    def _readme_ok(self) -> bool:
        readme = self.ctx.workspace / "README.md"
        if not readme.is_file():
            return False
        text = readme.read_text(encoding="utf-8", errors="replace")
        return all(keyword in text for keyword in ("安装", "运行", "测试"))

    async def _ensure_readme(self, state: RunState, *, force: bool = False) -> None:
        readme = self.ctx.workspace / "README.md"
        if readme.exists() and not force:
            return
        step = self.ctx.begin_step(state)
        existing = ""
        if readme.exists():
            existing = readme.read_text(encoding="utf-8", errors="replace")[:4000]
        brief = (
            f"## 规格\n\n{self.ctx.read_artifact('spec.md')}\n\n"
            f"## 设计\n\n{self.ctx.read_artifact('design.md')}\n\n"
            + (f"## 现有 README（需要保留其中的有效信息）\n\n{existing}\n\n" if existing else "")
            + "请写一份 README：必须包含「安装」「运行」「测试」三节（标题就叫这三个词），"
            "命令要与项目实际一致。"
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
            {"path": "README.md", "content": content, "allow_overwrite": True},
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

        # 真实模式：在干净副本里重跑安装/构建/测试/启动，而不是复用 run 的工作区
        step = self.ctx.begin_step(state)
        language = self.ctx.language
        if language is None:
            from devagent.core.bootstrap import detect_language

            language = detect_language(self.ctx.workspace)
            self.ctx.language = language
        checker = DoDChecker(self.ctx.store, language, events=self.ctx.events)
        result = await checker.run(state, clean_dir=clean_dir_for(self.ctx.store))
        self.ctx.emit(
            EventKind.DECISION,
            state,
            {"decision": "dod_clean_room", "verified": result["verified"], "step": step},
        )
        checks: dict[str, bool | None] = dict(result["checks"])
        return checks

    @staticmethod
    def _failed_keys(dod: dict[str, bool | None]) -> list[str]:
        return [key for key, value in dod.items() if value is False]
