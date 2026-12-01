"""回滚到绿点。

策略升级到第 4 档时用：同一个错误已经试过换提示、换工具、缩范围，还是不行，
说明当前分支上的改动方向本身有问题——退回到最后一次**测试全绿**的提交重来，
比继续在错误的方向上加补丁更省。

绿点从哪来：`VerifyPhase` 每次全绿时记录当时的 HEAD（`state.green_commit`）。
没有绿点时退回到根提交（任务的基线状态）。

注意：这里直接用沙箱执行 `git reset --hard`，不走模型可见的 `git` 工具——
那个工具明确禁止 `--hard`（防止模型自己丢改动）。回滚是系统动作，必须可审计：
每次回滚都会写 `strategy_switch` 事件并记录目标提交。
"""

from __future__ import annotations

import structlog
from pydantic import BaseModel, Field

from devagent.core.context import RunContext
from devagent.core.types import RunState
from devagent.sandbox.base import SandboxError

log = structlog.get_logger(__name__)


class RollbackResult(BaseModel):
    ok: bool
    target: str | None = None
    previous: str | None = None
    reopened: list[str] = Field(default_factory=list)
    summary: str = ""


async def _git(ctx: RunContext, command: str) -> tuple[int, str]:
    if ctx.sandbox is None:
        return 1, "沙箱未初始化"
    try:
        result = await ctx.sandbox.exec(command, timeout_s=60.0)
    except SandboxError as exc:
        return 1, str(exc)
    return result.exit_code, (result.stdout or result.stderr).strip()


async def current_commit(ctx: RunContext) -> str | None:
    code, out = await _git(ctx, "git rev-parse HEAD")
    return out.splitlines()[0].strip() if code == 0 and out else None


async def root_commit(ctx: RunContext) -> str | None:
    code, out = await _git(ctx, "git rev-list --max-parents=0 HEAD")
    if code != 0 or not out:
        return None
    # 有多个根时取最早的那个
    return out.splitlines()[-1].strip()


async def rollback_to_green(ctx: RunContext, state: RunState) -> RollbackResult:
    if not (ctx.workspace / ".git").exists():
        return RollbackResult(ok=False, summary="工作区不是 git 仓库，无法回滚")

    previous = await current_commit(ctx)
    target = state.green_commit or await root_commit(ctx)
    if target is None:
        return RollbackResult(ok=False, summary="找不到可回滚的提交")
    if previous == target:
        return RollbackResult(
            ok=False, target=target, previous=previous, summary="已经在绿点上，无需回滚"
        )

    code, out = await _git(ctx, f"git reset --hard {target}")
    if code != 0:
        return RollbackResult(
            ok=False, target=target, previous=previous, summary=f"git reset 失败: {out[:200]}"
        )

    reopened: list[str] = []
    for task in state.plan:
        if task.status == "done":
            task.status = "pending"
            reopened.append(task.id)

    log.info("rollback_done", target=target, previous=previous, reopened=reopened)
    return RollbackResult(
        ok=True,
        target=target,
        previous=previous,
        reopened=reopened,
        summary=(
            f"回滚到 {target[:8]}（原 {previous[:8] if previous else '?'}），"
            f"重开 {len(reopened)} 个任务"
        ),
    )
