"""评测运行器：把任务文件跑成"可比较的结果"。

三态结果，且 **skip 必须带原因**：
- `pass`：phase=done + DoD 无 False + 独立跑测试通过 + 测试未被改动 + review 非 fail
- `fail`：跑到头但没满足上面任一条（原因写清楚是哪一条）
- `skip`：环境不满足（工具链缺失、没有密钥），**不算通过也不算失败**

为什么坚持"独立跑测试"：agent 自述的"测试通过"不算数，必须由评测器在它留下的工作区里
重新执行一次测试命令。这是整个项目"事实来自工作区"原则的最后一道落地。
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog
from pydantic import BaseModel, Field

from devagent.core.bootstrap import DEFAULT_PROMPTS_DIR, build_tools, create_run
from devagent.core.context import RunContext
from devagent.core.machine import StateMachine
from devagent.core.phases import build_handlers
from devagent.core.tasks import TaskSpec, hash_protected, load_task
from devagent.core.types import Budget, Phase, RunMode, RunState
from devagent.lang.probe import probe_language
from devagent.lang.registry import LanguageRegistry
from devagent.sandbox.local import LocalSandbox

log = structlog.get_logger(__name__)

TASKS_DIR = Path("evals/tasks")
RESULTS_DIR = Path("evals/results")


class TaskOutcome(BaseModel):
    task_id: str
    status: str  # pass / fail / skip
    reason: str = ""
    run_id: str | None = None
    steps: int = 0
    duration_s: float = 0.0
    tokens: int = 0
    cost_usd: float = 0.0
    cost_known: bool = False
    dod: dict[str, bool | None] = Field(default_factory=dict)
    checks: dict[str, bool] = Field(default_factory=dict)
    weight: float = 1.0
    # 任务声明的语言（来自任务文件），用于自动统计语言覆盖
    language: str | None = None

    @property
    def passed(self) -> bool:
        return self.status == "pass"


class EvalSummary(BaseModel):
    started_at: datetime
    finished_at: datetime
    provider: str
    model: str | None = None
    results: list[TaskOutcome] = Field(default_factory=list)
    env: dict[str, Any] = Field(default_factory=dict)

    @property
    def pass_count(self) -> int:
        return sum(1 for item in self.results if item.status == "pass")

    @property
    def fail_count(self) -> int:
        return sum(1 for item in self.results if item.status == "fail")

    @property
    def skip_count(self) -> int:
        return sum(1 for item in self.results if item.status == "skip")

    @property
    def total_weight(self) -> float:
        return sum(item.weight for item in self.results) or 1.0

    @property
    def weighted_score(self) -> float:
        earned = sum(item.weight for item in self.results if item.status == "pass")
        return round(earned / self.total_weight, 4)

    @property
    def pass_rate(self) -> float:
        counted = [item for item in self.results if item.status != "skip"]
        if not counted:
            return 0.0
        return round(sum(1 for item in counted if item.status == "pass") / len(counted), 4)


class EvalRunner:
    def __init__(
        self,
        *,
        provider: str = "deepseek",
        tasks_dir: Path = TASKS_DIR,
        runs_root: Path = Path("runs"),
        max_steps: int = 60,
        budget_cost: float = 1.5,
        task_timeout_s: float = 1500.0,
        prompts_dir: Path = DEFAULT_PROMPTS_DIR,
    ) -> None:
        self.provider = provider
        self.tasks_dir = tasks_dir
        self.runs_root = runs_root
        self.max_steps = max_steps
        self.budget_cost = budget_cost
        self.task_timeout_s = task_timeout_s
        self.prompts_dir = prompts_dir

    # ------------------------------------------------------------------ #
    def task_paths(self) -> list[Path]:
        return sorted(self.tasks_dir.glob("*.yaml"))

    async def run_all(
        self, *, only: list[str] | None = None, limit: int | None = None
    ) -> EvalSummary:
        paths = self.task_paths()
        if only:
            wanted = set(only)
            paths = [p for p in paths if p.stem in wanted]
        if limit:
            paths = paths[:limit]

        started = datetime.now(UTC)
        results: list[TaskOutcome] = []
        model: str | None = None
        for path in paths:
            outcome = await self.run_task(path)
            results.append(outcome)
            log.info(
                "eval_task_done",
                task=outcome.task_id,
                status=outcome.status,
                reason=outcome.reason[:120],
            )
            if model is None and outcome.run_id:
                model = self._model_of(outcome.run_id)

        summary = EvalSummary(
            started_at=started,
            finished_at=datetime.now(UTC),
            provider=self.provider,
            model=model,
            results=results,
            env=await self.collect_env(),
        )
        self._persist(summary)
        return summary

    # ------------------------------------------------------------------ #
    async def run_task(self, path: Path) -> TaskOutcome:
        task_id = path.stem
        try:
            spec = load_task(path)
        except Exception as exc:  # noqa: BLE001
            return TaskOutcome(task_id=task_id, status="fail", reason=f"任务文件非法: {exc}")

        language = LanguageRegistry.load().get(spec.language) if spec.language else None
        if spec.language and language is None:
            return TaskOutcome(
                task_id=spec.id,
                status="skip",
                reason=f"没有语言配置: {spec.language}",
                language=spec.language,
            )
        if language is not None:
            toolchain = await probe_language(language)
            if not toolchain.ready:
                return TaskOutcome(
                    task_id=spec.id,
                    status="skip",
                    reason=f"工具链缺失: {', '.join(toolchain.missing)}",
                    language=spec.language,
                )
        if self.provider != "mock" and not os.environ.get("DEVAGENT_LLM_API_KEY"):
            return TaskOutcome(
                task_id=spec.id, status="skip", reason="未设置 DEVAGENT_LLM_API_KEY"
            )

        started = time.perf_counter()
        ctx = None
        state = None
        timed_out = False
        try:
            ctx, state = await create_run(
                requirement=spec.requirement,
                runs_root=self.runs_root,
                provider_kind=self.provider,
                mode=RunMode.REAL,
                budget=Budget(max_steps=self.max_steps, max_cost_usd=self.budget_cost),
                prompts_dir=self.prompts_dir,
                task=spec,
            )
            machine = StateMachine(
                ctx,
                build_handlers(ctx),
                max_phase_retries=state.budget.max_phase_retries,
            )
            state = await asyncio.wait_for(machine.run(state), self.task_timeout_s)
        except TimeoutError:
            timed_out = True
        except Exception as exc:
            log.exception("eval_task_crashed", task=spec.id)
            return TaskOutcome(
                task_id=spec.id, status="fail", reason=f"运行异常: {type(exc).__name__}: {exc}"
            )
        finally:
            if ctx is not None:
                await ctx.aclose()

        duration = time.perf_counter() - started
        if state is None or ctx is None:
            return TaskOutcome(
                task_id=spec.id, status="fail", reason="运行未产生状态", duration_s=duration
            )

        checks, reason = await self._evaluate(spec, ctx, state, timed_out)
        verdict = "pass" if all(checks.values()) else "fail"
        return TaskOutcome(
            task_id=spec.id,
            status=verdict,
            reason=reason if verdict == "fail" else "",
            run_id=state.run_id,
            steps=state.step,
            duration_s=round(duration, 1),
            tokens=state.usage.total_tokens,
            cost_usd=state.usage.cost_usd,
            cost_known=state.usage.cost_known,
            dod=dict(state.dod),
            checks=checks,
            language=spec.language,
        )

    # ------------------------------------------------------------------ #
    async def _evaluate(
        self, spec: TaskSpec, ctx: RunContext, state: RunState, timed_out: bool
    ) -> tuple[dict[str, bool], str]:
        checks: dict[str, bool] = {}
        reasons: list[str] = []

        checks["not_timeout"] = not timed_out
        if timed_out:
            reasons.append(f"超过 {self.task_timeout_s:.0f}s 超时")

        checks["done"] = state.phase is Phase.DONE
        if not checks["done"]:
            reasons.append(f"最终阶段是 {state.phase.value}（{state.last_error or '无错误信息'}）")

        checks["dod"] = not any(value is False for value in state.dod.values())
        if not checks["dod"]:
            failed = [key for key, value in state.dod.items() if value is False]
            reasons.append(f"DoD 未通过: {failed}")

        # 独立复核：评测器自己再跑一遍测试，不采信 agent 自述
        if spec.test_command:
            checks["independent_test"] = await self._independent_test(ctx, spec.test_command)
            if not checks["independent_test"]:
                reasons.append("独立跑测试未通过")

        # 任务声明的受保护路径不许被改（通常是预置测试；工作区为空的任务没有这一项）
        if state.protected_hashes:
            current = hash_protected(
                ctx.workspace, state.protected_paths or sorted(state.protected_hashes)
            )
            changed = sorted(
                {path for path, _ in set(state.protected_hashes.items()) ^ set(current.items())}
            )
            checks["protected_unchanged"] = not changed
            if changed:
                reasons.append(f"受保护文件被改动: {changed}")

        review = ctx.read_artifact("review.json")
        if review:
            try:
                checks["review"] = json.loads(review).get("verdict") != "fail"
            except json.JSONDecodeError:
                checks["review"] = False
            if not checks["review"]:
                reasons.append("代码审查判 fail")

        return checks, "；".join(reasons)

    async def _independent_test(self, ctx: RunContext, command: str) -> bool:
        sandbox = LocalSandbox(ctx.workspace, run_id=f"eval-{ctx.store.run_id}")
        await sandbox.start()
        try:
            result = await sandbox.exec(command, timeout_s=900.0)
            return result.exit_code == 0
        except Exception:  # noqa: BLE001
            return False
        finally:
            await sandbox.stop()

    # ------------------------------------------------------------------ #
    async def collect_env(self) -> dict[str, Any]:
        from devagent.sandbox.docker import DockerSandbox

        docker_ok, docker_detail = await DockerSandbox.probe()
        languages = {}
        for config in LanguageRegistry.load().all():
            status = await probe_language(config)
            languages[config.id] = {"ready": status.ready, "missing": status.missing}
        return {
            "docker": {"available": docker_ok, "detail": docker_detail},
            "languages": languages,
            "platform": os.uname().sysname,
            "machine": os.uname().machine,
        }

    def _model_of(self, run_id: str) -> str | None:
        """优先读 state.json；老 run 没有该字段时，从留痕的请求里取真实模型名。"""
        state_path = self.runs_root / run_id / "state.json"
        try:
            model = json.loads(state_path.read_text(encoding="utf-8")).get("model")
            if model:
                return str(model)
        except (OSError, json.JSONDecodeError):
            pass

        prompts = self.runs_root / run_id / "prompts"
        for path in sorted(prompts.glob("*.json"))[:5]:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            model = (payload.get("response") or {}).get("model")
            if model:
                return str(model)
        return None

    def _persist(self, summary: EvalSummary) -> Path:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = summary.started_at.strftime("%Y%m%d-%H%M%S")
        path = RESULTS_DIR / f"{stamp}.json"
        path.write_text(summary.model_dump_json(indent=2), encoding="utf-8")
        latest = RESULTS_DIR / "latest.json"
        latest.write_text(summary.model_dump_json(indent=2), encoding="utf-8")
        return path


def load_latest(results_dir: Path = RESULTS_DIR) -> EvalSummary | None:
    path = results_dir / "latest.json"
    if not path.exists():
        return None
    try:
        return EvalSummary.model_validate_json(path.read_text(encoding="utf-8"))
    except ValueError:
        return None


__all__ = ["EvalRunner", "EvalSummary", "TaskOutcome", "build_tools", "load_latest"]
