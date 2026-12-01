"""运行上下文：把服务依赖收进一个对象，阶段处理器只认它。

刻意用普通类而不是 Pydantic：这里装的是有状态的服务（连接、计数器、文件句柄），
不是要序列化的数据。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from devagent.core.budget import BudgetTracker
from devagent.core.events import EventStore
from devagent.core.state import StateStore
from devagent.core.types import EventKind, Phase, RunMode, RunState
from devagent.llm.structured import LLMClient
from devagent.roles.registry import RoleRegistry
from devagent.tools.base import ToolContext
from devagent.tools.registry import ToolRegistry


class RunContext:
    def __init__(
        self,
        *,
        store: StateStore,
        events: EventStore,
        llm: LLMClient,
        tools: ToolRegistry,
        roles: RoleRegistry,
        budget: BudgetTracker,
        mode: RunMode,
        interactive: bool = False,
        asker: Callable[[str], str] | None = None,
    ) -> None:
        self.store = store
        self.events = events
        self.llm = llm
        self.tools = tools
        self.roles = roles
        self.budget = budget
        self.mode = mode
        self.interactive = interactive
        self.asker = asker

    # ------------------------------------------------------------------ #
    @property
    def run_id(self) -> str:
        return self.store.run_id

    @property
    def workspace(self) -> Path:
        return self.store.workspace

    @property
    def artifacts(self) -> Path:
        return self.store.artifacts

    @property
    def dry_run(self) -> bool:
        return self.mode is RunMode.DRY_RUN

    def tool_ctx(self) -> ToolContext:
        return ToolContext(
            run_id=self.run_id,
            workspace=self.workspace,
            mode=self.mode,
            dry_run=self.dry_run,
        )

    # ------------------------------------------------------------------ #
    def begin_step(self, state: RunState) -> int:
        """进入一个新 step：先加计数再查预算，保证"最多 N 步"是硬上限。"""
        state.step += 1
        self.budget.check(state)
        return state.step

    def emit(
        self,
        kind: EventKind,
        state: RunState,
        payload: dict[str, object] | None = None,
        *,
        phase: Phase | None = None,
    ) -> None:
        self.events.append(
            kind,
            phase=phase or state.phase,
            step=state.step,
            payload=dict(payload or {}),
        )

    def read_artifact(self, name: str) -> str:
        return self.store.read_artifact(name) or ""

    def write_artifact(self, name: str, text: str) -> None:
        self.store.write_artifact(name, text)
