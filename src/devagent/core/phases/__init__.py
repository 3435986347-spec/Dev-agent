"""阶段处理器导出。"""

from __future__ import annotations

from devagent.core.context import RunContext
from devagent.core.machine import PhaseHandler
from devagent.core.phases.clarify import ClarifyPhase
from devagent.core.phases.deliver import DeliverPhase
from devagent.core.phases.design import DesignPhase
from devagent.core.phases.fix import FixPhase
from devagent.core.phases.implement import ImplementPhase
from devagent.core.phases.plan import PlanPhase
from devagent.core.phases.review import ReviewPhase
from devagent.core.phases.verify import VerifyPhase
from devagent.core.types import Phase


def build_handlers(ctx: RunContext) -> dict[Phase, PhaseHandler]:
    handlers: list[PhaseHandler] = [
        ClarifyPhase(ctx),
        DesignPhase(ctx),
        PlanPhase(ctx),
        ImplementPhase(ctx),
        VerifyPhase(ctx),
        FixPhase(ctx),
        ReviewPhase(ctx),
        DeliverPhase(ctx),
    ]
    return {handler.phase: handler for handler in handlers}


__all__ = [
    "ClarifyPhase",
    "DeliverPhase",
    "DesignPhase",
    "FixPhase",
    "ImplementPhase",
    "PlanPhase",
    "ReviewPhase",
    "VerifyPhase",
    "build_handlers",
]
