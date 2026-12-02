"""装配层：把 provider / sandbox / tools / roles / 事件 / 预算 组装成一次可运行的 run。

CLI 与测试都从这里进，避免"CLI 里能跑、测试里跑不起来"的两套装配逻辑。
"""

from __future__ import annotations

import os
import secrets
from datetime import datetime
from pathlib import Path

from devagent.core.budget import BudgetTracker
from devagent.core.context import RunContext
from devagent.core.events import EventStore
from devagent.core.state import StateStore, workspace_fingerprint
from devagent.core.tasks import TaskSpec, hash_protected, seed_workspace
from devagent.core.types import Budget, EventKind, RunMode, RunState
from devagent.errors import ConfigError, WorkspaceMismatchError
from devagent.lang.models import LanguageConfig
from devagent.lang.registry import LanguageRegistry
from devagent.llm.base import LLMProvider
from devagent.llm.fixtures import FixtureResponder
from devagent.llm.mock import MockProvider
from devagent.llm.openai_compat import provider_from_env
from devagent.llm.pricing import Pricing, load_prices
from devagent.llm.replay import ReplayProvider
from devagent.llm.structured import LLMClient
from devagent.roles.registry import RoleRegistry
from devagent.sandbox.backends import (
    LOCAL_RISK_NOTICE,
    allow_local,
    resolve_backend,
)
from devagent.sandbox.base import Sandbox
from devagent.sandbox.local import LocalSandbox
from devagent.sandbox.policy import PolicyEngine, PolicyHookAdapter
from devagent.tools.dryrun import DRYRUN_TOOLS
from devagent.tools.fs import FS_TOOLS
from devagent.tools.git import GitTool
from devagent.tools.http import HttpRequest
from devagent.tools.patch import ApplyDiff
from devagent.tools.pkg import PkgTool
from devagent.tools.registry import ToolRegistry
from devagent.tools.search import SearchSymbol, SearchText
from devagent.tools.shell import ShellExec
from devagent.tools.testrunner import TestRun

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PROMPTS_DIR = REPO_ROOT / "prompts"
DEFAULT_PRICING_FILE = REPO_ROOT / "config" / "pricing.yaml"
DEFAULT_LANG_DIR = REPO_ROOT / "languages"

REAL_TOOLS = (
    ShellExec,
    GitTool,
    PkgTool,
    TestRun,
    SearchText,
    SearchSymbol,
    ApplyDiff,
    HttpRequest,
)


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
        # `--provider deepseek` 必须自带该家的端点与模型默认值。
        # 否则只设了 API key 的用户会打到 openai.com 并收到 401——
        # 报错信息看起来像"密钥错了"，实际是端点错了（M7.0 干净复现时踩到）。
        # 环境变量仍然优先，可以覆盖。
        base_url = os.environ.get("DEVAGENT_LLM_BASE_URL")
        model = os.environ.get("DEVAGENT_LLM_MODEL")
        if normalized == "deepseek":
            base_url = base_url or "https://api.deepseek.com/v1"
            model = model or "deepseek-flash"
        return provider_from_env(
            model=model, base_url=base_url, pricing=pricing, record_dir=record_dir
        )
    raise ConfigError(f"未知 provider: {kind}（可选: mock / deepseek / openai / replay）")


def build_tools(
    *,
    dry_run: bool,
    events: EventStore,
    policy: PolicyHookAdapter | None = None,
    sandbox: Sandbox | None = None,
) -> ToolRegistry:
    """dry-run 只注册模拟执行器；真实运行注册全部工具并挂策略。"""
    if not dry_run and sandbox is None:
        raise ConfigError("真实运行必须提供沙箱")

    tools: list[object] = list(FS_TOOLS)
    # 浏览器工具只在真实模式注册：dry-run 里没有真服务可开，
    # 而且它要起 Chromium，代价不小。
    if not dry_run:
        from devagent.tools.browser import BrowserTool

        tools.append(BrowserTool())
    tools.extend(DRYRUN_TOOLS if dry_run else REAL_TOOLS)
    return ToolRegistry(tools, events=events, policy=policy)  # type: ignore[arg-type]


def detect_language(workspace: Path, lang_dir: Path = DEFAULT_LANG_DIR) -> LanguageConfig | None:
    return LanguageRegistry.load(lang_dir).detect(workspace)


def create_sandbox(
    workspace: Path,
    *,
    run_id: str,
    backend: str | None = None,
    allow_local_run: bool = False,
) -> Sandbox:
    """按注册表创建沙箱。默认选"已验证的最强后端"。

    local 后端的闸门在这里再做一次（`_prepare_services` 已经拦过一次）：
    `create_sandbox` 是公开函数，直接调它也必须过 `DEVAGENT_ALLOW_LOCAL` 这道门。
    """
    chosen = resolve_backend(backend)
    if chosen == "seatbelt":
        from devagent.sandbox.seatbelt import SeatbeltSandbox

        sandbox: Sandbox = SeatbeltSandbox(workspace, run_id=run_id)
        return sandbox
    if chosen == "docker":
        from devagent.sandbox.docker import DockerSandbox

        return DockerSandbox(workspace, run_id=run_id)
    if chosen != "local":
        raise ConfigError(f"未知沙箱后端: {chosen}（可选 seatbelt / docker / local）")
    if not (allow_local_run or allow_local()):
        raise ConfigError(LOCAL_RISK_NOTICE)
    return LocalSandbox(workspace, run_id=run_id)


def _prepare_services(
    store: StateStore,
    *,
    interactive: bool,
    backend: str | None = None,
    allow_local_run: bool = False,
) -> tuple[Sandbox | None, PolicyHookAdapter | None, LanguageConfig | None]:
    language = detect_language(store.workspace)
    policy = PolicyEngine.load().as_hook(interactive=interactive)
    chosen = resolve_backend(backend)

    if chosen == "local" and not (allow_local_run or allow_local()):
        # 默认拒绝：local 只防手滑，不能拿它跑不可信代码。
        # 需要显式 DEVAGENT_ALLOW_LOCAL=1（评测与开发脚本在代码里显式传 allow_local_run）。
        raise ConfigError(LOCAL_RISK_NOTICE)

    sandbox: Sandbox | None = create_sandbox(
        store.workspace,
        run_id=store.run_id,
        backend=chosen,
        # 上面已经过了闸门，这里显式放行，避免 create_sandbox 再拦一次
        allow_local_run=True,
    )
    return sandbox, policy, language


def _build_context(
    *,
    store: StateStore,
    state: RunState,
    provider: LLMProvider,
    prompts_dir: Path,
    interactive: bool,
    asker: object | None,
    sandbox: Sandbox | None,
    language: LanguageConfig | None,
    policy: PolicyHookAdapter | None,
) -> RunContext:
    events = EventStore(store.run_dir, state.run_id)
    llm = LLMClient(provider, events=events, on_usage=state.usage.add)
    tools = build_tools(
        dry_run=state.mode is RunMode.DRY_RUN, events=events, policy=policy, sandbox=sandbox
    )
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
        sandbox=sandbox,
        language=language,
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
    task: TaskSpec | None = None,
    sandbox_backend: str | None = None,
    allow_local_run: bool = False,
) -> tuple[RunContext, RunState]:
    run_id = run_id or generate_run_id()
    store = StateStore(runs_root, run_id)
    state = store.create(requirement, mode=mode, budget=budget)

    if task is not None:
        seeded, baseline = await seed_workspace(task, store.workspace, run_id=run_id)
        state.workspace_fingerprint = workspace_fingerprint(store.workspace)
        if task.language:
            state.language = task.language
        state.protected_paths = task.protected_paths
        state.protected_hashes = hash_protected(store.workspace, task.protected_paths)
        state.baseline_commit = baseline
        override = task.expect.get("dev_server")
        if isinstance(override, dict):
            state.dev_server = dict(override)
        state.notes.append(f"task:{task.id}（预置 {len(seeded)} 个文件）")
        store.save(state)
    provider = build_provider(provider_kind, record_dir=store.prompts_dir)
    state.model = getattr(provider, "model", None)

    sandbox: Sandbox | None = None
    policy: PolicyHookAdapter | None = None
    language: LanguageConfig | None = None
    if mode is not RunMode.DRY_RUN:
        sandbox, policy, language = _prepare_services(
            store,
            interactive=interactive,
            backend=sandbox_backend,
            allow_local_run=allow_local_run,
        )
        state.language = language.id if language else None

    ctx = _build_context(
        store=store,
        state=state,
        provider=provider,
        prompts_dir=prompts_dir,
        interactive=interactive,
        asker=asker,
        sandbox=sandbox,
        language=language,
        policy=policy,
    )
    ctx.emit(
        EventKind.RUN_STARTED,
        state,
        {
            "requirement": requirement[:300],
            "mode": mode.value,
            "provider": provider_kind,
            "model": state.model,
            "language": state.language,
            "sandbox": sandbox.backend if sandbox else None,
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
    sandbox_backend: str | None = None,
    allow_local_run: bool = False,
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
            "如果确认要继续，用 --force；否则先手动把工作区恢复到记录点。"
        )

    provider = build_provider(provider_kind, record_dir=store.prompts_dir)
    sandbox: Sandbox | None = None
    policy: PolicyHookAdapter | None = None
    language: LanguageConfig | None = None
    if state.mode is not RunMode.DRY_RUN:
        sandbox, policy, language = _prepare_services(
            store,
            interactive=interactive,
            backend=sandbox_backend,
            allow_local_run=allow_local_run,
        )

    ctx = _build_context(
        store=store,
        state=state,
        provider=provider,
        prompts_dir=prompts_dir,
        interactive=interactive,
        asker=asker,
        sandbox=sandbox,
        language=language,
        policy=policy,
    )
    ctx.emit(
        EventKind.RUN_RESUMED,
        state,
        {"phase": state.phase.value, "step": state.step, "force": force},
    )
    return ctx, state
