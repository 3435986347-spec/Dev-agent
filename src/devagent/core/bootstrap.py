"""装配层：把 provider / tools / roles / 事件 / 预算 组装成一次可运行的 run。

CLI 与测试都从这里进，避免"CLI 里能跑、测试里跑不起来"的两套装配逻辑。
"""

from __future__ import annotations

import secrets
from datetime import datetime
from pathlib import Path

from devagent.core.budget import BudgetTracker
from devagent.core.context import RunContext
from devagent.core.events import EventStore
from devagent.core.state import StateStore, workspace_fingerprint
from devagent.core.types import Budget, EventKind, RunMode, RunState
from devagent.errors import ConfigError, WorkspaceMismatchError
from devagent.llm.base import LLMProvider
from devagent.llm.fixtures import FixtureResponder
from devagent.llm.mock import MockProvider
from devagent.llm.openai_compat import provider_from_env
from devagent.llm.pricing import Pricing, load_prices
from devagent.llm.replay import ReplayProvider
from devagent.llm.structured import LLMClient
from devagent.roles.registry import RoleRegistry
from devagent.tools.dryrun import DRYRUN_TOOLS
from devagent.tools.fs import FS_TOOLS
from devagent.tools.registry import ToolRegistry

DEFAULT_PROMPTS_DIR = Path(__file__).resolve().parents[3] / "prompts"
DEFAULT_PRICING_FILE = Path(__file__).resolve().parents[3] / "config" / "pricing.yaml"


def generate_run_id() -> str:
    return f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"


def build_provider(
    kind: str,
    *,
    record_dir: Path | None = None,
    pricing_file: Path = DEFAULT_PRICING_FILE,
) -> LLMProvider:
    normalized = kind.lower()
    if normalized in {"mock", "fixture", "dryrun"}:
        return MockProvider(FixtureResponder(), model="fixture")
    if normalized == "replay":
        if record_dir is None:
            raise ConfigError("replay 模式需要提供 runs/<id>/prompts 目录")
        return ReplayProvider(record_dir)
    if normalized in {"deepseek", "openai", "openai-compat", "compat"}:
        pricing = Pricing(load_prices(pricing_file))
        return provider_from_env(pricing=pricing, record_dir=record_dir)
    raise ConfigError(f"未知 provider: {kind}（可选: mock / deepseek / openai / replay）")


def build_tools(*, dry_run: bool, events: EventStore) -> ToolRegistry:
    tools: list[object] = list(FS_TOOLS)
    if dry_run:
        tools.extend(DRYRUN_TOOLS)
    return ToolRegistry(tools, events=events)  # type: ignore[arg-type]


def _build_context(
    *,
    store: StateStore,
    state: RunState,
    provider: LLMProvider,
    prompts_dir: Path,
    interactive: bool,
    asker: object | None,
) -> RunContext:
    events = EventStore(store.run_dir, state.run_id)
    llm = LLMClient(provider, events=events, on_usage=state.usage.add)
    tools = build_tools(dry_run=state.mode is RunMode.DRY_RUN, events=events)
    return RunContext(
        store=store,
        events=events,
        llm=llm,
        tools=tools,
        roles=RoleRegistry(prompts_dir),
        budget=BudgetTracker(state.budget),
        mode=state.mode,
        interactive=interactive,
        asker=asker,  # type: ignore[arg-type]
    )


async def create_run(
    *,
    requirement: str,
    runs_root: Path,
    provider_kind: str,
    mode: RunMode,
    budget: Budget | None = None,
    prompts_dir: Path = DEFAULT_PROMPTS_DIR,
    interactive: bool = False,
    asker: object | None = None,
    run_id: str | None = None,
) -> tuple[RunContext, RunState]:
    run_id = run_id or generate_run_id()
    store = StateStore(runs_root, run_id)
    state = store.create(requirement, mode=mode, budget=budget)
    provider = build_provider(provider_kind, record_dir=store.prompts_dir)
    ctx = _build_context(
        store=store,
        state=state,
        provider=provider,
        prompts_dir=prompts_dir,
        interactive=interactive,
        asker=asker,
    )
    ctx.emit(
        EventKind.RUN_STARTED,
        state,
        {
            "requirement": requirement[:300],
            "mode": mode.value,
            "provider": provider_kind,
            "budget": state.budget.model_dump(),
        },
    )
    return ctx, state


async def resume_run(
    *,
    run_id: str,
    runs_root: Path,
    provider_kind: str,
    prompts_dir: Path = DEFAULT_PROMPTS_DIR,
    interactive: bool = False,
    asker: object | None = None,
    force: bool = False,
) -> tuple[RunContext, RunState]:
    store = StateStore(runs_root, run_id)
    state = store.load()
    if state.is_terminal:
        raise ConfigError(f"run {run_id} 已处于终态 {state.phase.value}，无需恢复")

    recorded = state.workspace_fingerprint
    current = workspace_fingerprint(store.workspace)
    if recorded and current != recorded and not force:
        raise WorkspaceMismatchError(
            f"工作区指纹不一致（记录 {recorded}，当前 {current}）。"
            "如果确认要继续，用 --force；否则用 --rewind 回退到记录点。"
        )

    provider = build_provider(provider_kind, record_dir=store.prompts_dir)
    ctx = _build_context(
        store=store,
        state=state,
        provider=provider,
        prompts_dir=prompts_dir,
        interactive=interactive,
        asker=asker,
    )
    ctx.emit(
        EventKind.RUN_RESUMED,
        state,
        {"phase": state.phase.value, "step": state.step, "force": force},
    )
    return ctx, state
