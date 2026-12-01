"""Web UI 的运行管理：启动、观察、提问、取消。

设计取舍：

1. **观察走文件，不走内存对象**。UI 读的是 `runs/<id>/events.jsonl`，所以它既能看
   Web 里启动的 run，也能看命令行启动的 run——不需要为"查看器"再造一套数据通道。
2. **提问走 Future**。澄清阶段会问用户问题，Web 模式下的 asker 是一个协程：
   它把问题挂到队列上，等 `/answer` 接口 resolve 对应的 Future。这样"等用户输入"
   期间事件循环是活的，页面还能继续收事件。
3. **取消用 Task.cancel()**，并等它真正结束再返回，避免"接口说取消了、后台还在跑"。
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog

from devagent.core.bootstrap import DEFAULT_PROMPTS_DIR, create_run
from devagent.core.machine import StateMachine
from devagent.core.phases import build_handlers
from devagent.core.tasks import load_task
from devagent.core.types import Budget, Phase, RunMode, utcnow

log = structlog.get_logger(__name__)

PHASE_ORDER: tuple[str, ...] = (
    "clarify",
    "design",
    "plan",
    "implement",
    "verify",
    "fix",
    "review",
    "deliver",
)


@dataclass
class _Session:
    run_id: str
    task: asyncio.Task[Any]
    question: asyncio.Future[str] | None = None
    question_text: str = ""
    cancelled: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


class RunBusyError(RuntimeError):
    """该 run 没有在等待回答（例如它由命令行启动，或已经结束）。"""


class RunManager:
    def __init__(
        self,
        runs_dir: Path = Path("runs"),
        prompts_dir: Path = DEFAULT_PROMPTS_DIR,
        question_timeout_s: float = 300.0,
    ):
        self.runs_dir = runs_dir
        self.prompts_dir = prompts_dir
        # 用户在界面上不回答时不能把 run 永久挂住：超时后按"默认方案处理"继续。
        # 实测过没有超时的后果：关掉浏览器，run 就卡在 clarify 不动了。
        self.question_timeout_s = question_timeout_s
        self._sessions: dict[str, _Session] = {}

    # ------------------------------------------------------------------ #
    # 启动与取消
    # ------------------------------------------------------------------ #
    async def start(
        self,
        *,
        requirement: str,
        provider: str = "deepseek",
        dry_run: bool = False,
        max_steps: int = 120,
        budget_cost: float = 3.0,
        interactive: bool = True,
        task_file: str | None = None,
        allow_local: bool = False,
    ) -> str:
        spec = load_task(Path(task_file)) if task_file else None
        if spec is not None:
            requirement = spec.requirement

        async def asker(question: str) -> str:
            session = self._sessions.get(run_id)
            if session is None:
                return "（未连接 UI，按默认方案处理）"
            loop = asyncio.get_running_loop()
            future: asyncio.Future[str] = loop.create_future()
            session.question = future
            session.question_text = question
            try:
                return await asyncio.wait_for(future, timeout=self.question_timeout_s)
            except TimeoutError:
                log.info("question_timeout", run_id=run_id, timeout_s=self.question_timeout_s)
                return "（长时间未回答，按默认方案处理）"
            finally:
                session.question = None
                session.question_text = ""

        ctx, state = await create_run(
            requirement=requirement,
            runs_root=self.runs_dir,
            provider_kind=provider,
            mode=RunMode.DRY_RUN if dry_run else RunMode.REAL,
            budget=Budget(max_steps=max_steps, max_cost_usd=budget_cost),
            prompts_dir=self.prompts_dir,
            interactive=interactive,
            asker=asker if interactive else None,
            task=spec,
            allow_local_run=allow_local,
        )
        run_id = state.run_id

        async def drive() -> None:
            machine = StateMachine(
                ctx, build_handlers(ctx), max_phase_retries=state.budget.max_phase_retries
            )
            try:
                await machine.run(state)
            except asyncio.CancelledError:
                # 取消也必须落盘成终态，否则界面会一直显示"运行中"，
                # 而且 resume 时会以为还能继续。
                log.info("web_run_cancelled", run_id=run_id)
                state.phase = Phase.BLOCKED
                state.last_error = "用户取消"
                state.finished_at = utcnow()
                ctx.store.save(state)
                raise
            except Exception:
                log.exception("web_run_crashed", run_id=run_id)
            finally:
                await ctx.aclose()

        task = asyncio.create_task(drive(), name=f"run-{run_id}")
        self._sessions[run_id] = _Session(run_id=run_id, task=task)
        task.add_done_callback(lambda _: self._sessions.pop(run_id, None))
        return run_id

    async def cancel(self, run_id: str) -> bool:
        session = self._sessions.get(run_id)
        if session is None:
            return False
        session.cancelled = True
        if session.question is not None and not session.question.done():
            session.question.set_result("（用户中止了本次运行）")
        session.task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(session.task), timeout=15)
        except (TimeoutError, asyncio.CancelledError):
            pass
        except Exception:  # noqa: BLE001 - 取消过程中的异常不影响返回
            log.info("cancel_finished_with_error", run_id=run_id)
        self._sessions.pop(run_id, None)
        return True

    # ------------------------------------------------------------------ #
    # 回答澄清问题
    # ------------------------------------------------------------------ #
    async def answer(self, run_id: str, text: str) -> None:
        session = self._sessions.get(run_id)
        if session is None or session.question is None or session.question.done():
            raise RunBusyError("该运行当前没有等待回答的问题")
        session.question.set_result(text)

    def pending_question(self, run_id: str) -> str | None:
        session = self._sessions.get(run_id)
        if session is None or session.question is None or session.question.done():
            return None
        return session.question_text

    # ------------------------------------------------------------------ #
    # 观察（只读文件，因此对 CLI 启动的 run 同样有效）
    # ------------------------------------------------------------------ #
    def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.runs_dir.is_dir():
            return []
        rows: list[dict[str, Any]] = []
        for path in self.runs_dir.iterdir():
            state_file = path / "state.json"
            if not path.is_dir() or not state_file.is_file():
                continue
            try:
                state = json.loads(state_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            rows.append(
                {
                    "run_id": path.name,
                    "requirement": (state.get("requirement") or "")[:120],
                    "phase": state.get("phase"),
                    "step": state.get("step", 0),
                    "updated_at": state.get("updated_at"),
                    "tokens": (state.get("usage") or {}).get("total_tokens", 0),
                    "live": path.name in self._sessions,
                }
            )
        rows.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
        return rows[:limit]

    def snapshot(self, run_id: str) -> dict[str, Any]:
        run_dir = self.runs_dir / run_id
        state_file = run_dir / "state.json"
        if not state_file.is_file():
            raise FileNotFoundError(run_id)
        state = json.loads(state_file.read_text(encoding="utf-8"))
        artifacts = sorted(
            item.name for item in (run_dir / "artifacts").glob("*") if item.is_file()
        )
        dod: dict[str, Any] = {}
        dod_file = run_dir / "artifacts" / "dod.json"
        if dod_file.is_file():
            try:
                dod = json.loads(dod_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                dod = {}
        return {
            "run_id": run_id,
            "requirement": state.get("requirement"),
            "phase": state.get("phase"),
            "step": state.get("step", 0),
            "usage": state.get("usage", {}),
            "budget": state.get("budget", {}),
            "language": state.get("language"),
            "model": state.get("model"),
            "dod": dod.get("checks", {}),
            "last_error": state.get("last_error"),
            "notes": state.get("notes", []),
            "plan": [
                {"id": t.get("id"), "title": t.get("title"), "status": t.get("status")}
                for t in state.get("plan", [])
            ],
            "artifacts": artifacts,
            "pending_question": self.pending_question(run_id),
            "live": run_id in self._sessions,
            "phase_order": list(PHASE_ORDER),
        }

    def read_events(self, run_id: str, after: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        path = self.runs_dir / run_id / "events.jsonl"
        if not path.is_file():
            return []
        rows: list[dict[str, Any]] = []
        try:
            with path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        # 正在写入的半行：跳过，下次再读
                        continue
                    if event.get("seq", 0) <= after:
                        continue
                    rows.append(event)
                    if len(rows) >= limit:
                        break
        except OSError:
            return []
        return rows

    def artifact_text(self, run_id: str, name: str) -> str:
        target = (self.runs_dir / run_id / "artifacts" / name).resolve()
        root = (self.runs_dir / run_id / "artifacts").resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise FileNotFoundError(name)
        return target.read_text(encoding="utf-8", errors="replace")

    def workspace_tree(self, run_id: str, limit: int = 400) -> list[str]:
        root = (self.runs_dir / run_id / "workspace").resolve()
        if not root.is_dir():
            return []
        skip = {".git", ".venv", "node_modules", "__pycache__", "dist", "build", "target"}
        rows: list[str] = []
        for path in sorted(root.rglob("*")):
            if any(part in skip for part in path.relative_to(root).parts):
                continue
            if path.is_file():
                rows.append(path.relative_to(root).as_posix())
            if len(rows) >= limit:
                break
        return rows

    def workspace_file(self, run_id: str, relative: str, limit: int = 200_000) -> str:
        root = (self.runs_dir / run_id / "workspace").resolve()
        target = (root / relative).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise FileNotFoundError(relative)
        text = target.read_text(encoding="utf-8", errors="replace")
        return text[:limit]


__all__ = ["PHASE_ORDER", "Phase", "RunBusyError", "RunManager"]


def now_ms() -> int:
    return int(time.time() * 1000)
