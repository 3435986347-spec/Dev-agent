"""阶段共用的渲染与工具函数。

放在一处的原因：spec/design/plan 的 Markdown 形状要稳定（测试与人工都要读），
散落在各阶段里迟早写歪。
"""

from __future__ import annotations

from pathlib import Path

from devagent.core.context import RunContext
from devagent.core.repomap import build_repomap
from devagent.core.tasks import is_protected
from devagent.core.types import Failure, Phase, PlanTask, RunState, ToolCode, ToolResult
from devagent.roles.schemas import DesignDoc, PatchPlan, PlanDoc, SpecDoc


def tail(text: str, lines: int = 30, chars: int = 3000) -> str:
    chunk = "\n".join(text.strip().splitlines()[-lines:])
    return chunk[-chars:]


def render_spec_md(spec: SpecDoc, requirement: str) -> str:
    scope_in = "\n".join(f"- {item}" for item in spec.scope_in) or "- （未指定）"
    scope_out = "\n".join(f"- {item}" for item in spec.scope_out) or "- （无）"
    acceptance = "\n".join(f"- {item}" for item in spec.acceptance) or "- （未指定）"
    assumptions = "\n".join(f"- {item}" for item in spec.assumptions) or "- （无）"
    return (
        f"# 规格：{spec.goal}\n\n"
        f"## 原始需求\n\n> {requirement.strip()}\n\n"
        f"## 目标\n\n{spec.goal}\n\n"
        f"## 范围\n\n### 做\n\n{scope_in}\n\n### 不做\n\n{scope_out}\n\n"
        f"## 验收标准\n\n{acceptance}\n\n"
        f"## 假设\n\n{assumptions}\n"
    )


def render_design_md(design: DesignDoc) -> str:
    modules = "\n".join(
        f"### {m.name}\n\n- 职责：{m.responsibility}\n- 文件：{', '.join(m.files)}"
        for m in design.modules
    )
    interfaces = "\n".join(f"- `{i.kind}`：{i.spec}" for i in design.interfaces)
    tests = "\n".join(
        f"- [{t.level}] {t.target}：{'; '.join(t.cases)}" for t in design.test_plan
    )
    risks = "\n".join(f"- {r.risk} → {r.mitigation}" for r in design.risks)
    stack = "，".join(
        f"{key}={value}"
        for key, value in design.stack.model_dump().items()
        if value
    )
    return (
        "# 设计\n\n"
        f"## 技术栈\n\n{stack}\n\n"
        f"## 模块\n\n{modules}\n\n"
        f"## 接口\n\n{interfaces}\n\n"
        f"## 测试计划\n\n{tests}\n\n"
        f"## 风险\n\n{risks}\n"
    )


def render_plan_md(plan: PlanDoc) -> str:
    lines = ["# 任务计划\n"]
    for task in plan.tasks:
        deps = f"（依赖 {', '.join(task.deps)}）" if task.deps else ""
        lines.append(
            f"## {task.id} {task.title}{deps}\n\n"
            f"- 目标：{task.goal}\n"
            f"- 文件：{', '.join(task.files)}\n"
            f"- 验收：`{task.acceptance}`\n"
        )
    return "\n".join(lines)


def validate_dag(tasks: list[PlanTask]) -> str | None:
    """返回错误信息，None 表示合法（无重复 id、依赖存在、无环）。"""
    ids = [task.id for task in tasks]
    if len(ids) != len(set(ids)):
        return f"任务 id 重复: {ids}"
    known = set(ids)
    for task in tasks:
        missing = [dep for dep in task.deps if dep not in known]
        if missing:
            return f"{task.id} 依赖了不存在的任务: {missing}"

    indegree = {task.id: len(task.deps) for task in tasks}
    children: dict[str, list[str]] = {task.id: [] for task in tasks}
    for task in tasks:
        for dep in task.deps:
            children[dep].append(task.id)
    queue = [task_id for task_id, degree in indegree.items() if degree == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for child in children[current]:
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    if visited != len(tasks):
        cycle = [task_id for task_id, degree in indegree.items() if degree > 0]
        return f"任务依赖存在环: {cycle}"
    return None


def build_failures(
    suite: str, command: str, ok: bool, exit_code: int | None, output: str
) -> list[Failure]:
    if ok:
        return []
    return [
        Failure(
            name=suite,
            command=command,
            exit_code=exit_code,
            signature=f"{suite}|exit={exit_code}",
            output_tail=tail(output),
        )
    ]


def language_pitfalls(ctx: RunContext) -> str:
    """把语言配置里的"常见坑"渲染进提示词。

    这些坑是踩过之后写下来的，如果只存在 YAML 里不给模型看，等于没写。
    （实测：fastapi 的 TestClient 需要 httpx，模型漏依赖 → 测试全 ImportError，
    修了 3 轮都没修对，因为调试器也不知道这条。）
    """
    language = ctx.language
    if language is None or not language.pitfalls:
        return ""
    lines = "\n".join(f"- {item}" for item in language.pitfalls)
    return f"\n## 该语言的常见坑（务必规避）\n\n{lines}\n"


def repo_map_for(ctx: RunContext, max_chars: int = 5000) -> str:
    return build_repomap(ctx.workspace, max_chars=max_chars)


def file_excerpts(ctx: RunContext, paths: list[str], per_file: int = 2500) -> str:
    """读取任务相关文件的片段。只读前 N 字符，避免把大文件整个塞进上下文。"""
    chunks: list[str] = []
    root = ctx.workspace.resolve()
    for relative in paths[:4]:
        try:
            target = (root / relative).resolve()
        except OSError:
            continue
        if not target.is_relative_to(root) or not target.is_file():
            continue
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        body = text[:per_file]
        suffix = "…（已截断）" if len(text) > per_file else ""
        chunks.append(f"### {relative}\n```\n{body}{suffix}\n```")
    return "\n\n".join(chunks) if chunks else "（这些文件还不存在）"


def _strategy_block(state: RunState) -> str:
    if not state.strategy_note:
        return ""
    return f"\n## 策略提示（上一轮回滚的原因）\n\n{state.strategy_note}\n"


def state_brief(state: RunState) -> str:
    done = [t.id for t in state.plan if t.status == "done"]
    pending = [t.id for t in state.pending_tasks()]
    return (
        f"- 当前阶段：{state.phase.value}\n"
        f"- 已完成任务：{done or '无'}\n"
        f"- 待办任务：{pending or '无'}\n"
        f"- 修复轮次：{state.fix_round}/{state.budget.max_fix_rounds}\n"
        f"- 预算用量：{state.usage.total_tokens} tokens / ${state.usage.cost_usd:.4f}\n"
        + _strategy_block(state)
    )


def workspace_has_code(workspace: Path) -> bool:
    code_suffixes = {".py", ".js", ".ts", ".java", ".go", ".rs", ".c", ".cpp", ".cs"}
    return any(
        path.is_file() and path.suffix in code_suffixes for path in workspace.rglob("*")
    )


async def apply_patch_plan(
    ctx: RunContext, plan: PatchPlan, state: RunState, *, phase: Phase
) -> tuple[bool, list[str], list[str]]:
    """把 PatchPlan 落到磁盘。返回 (是否全部成功, 已写文件, 错误列表)。

    处理三种情况：
    1. 新文件 → fs_write；
    2. 已有文件 + 给了 edits → fs_edit（精确补丁，优先）；
    3. 已有文件 + 只给了 content → 整文件替换（受控覆盖）。

    第 3 条是重试能收敛的关键：模型重做同一个任务时必然会重新输出完整内容，
    如果因为"文件已存在"而拒绝，任务就永远做不完（实测会卡在 implement 反复失败）。
    """
    applied: list[str] = []
    errors: list[str] = []
    tool_ctx = ctx.tool_ctx()

    if not plan.files:
        # 无需改动的任务（勘察、验证）是合法的，不算失败
        return True, [], []

    for patch in plan.files:
        if is_protected(state.protected_paths, patch.path):
            # 在写入时拦截，而不是等到审查/交付才发现。
            # 实测：模型为了补测试覆盖率擅自改了 tests/，审查连判 17 轮 fail，
            # 最后烧到步数预算耗尽——这种"事后发现"的代价太高。
            errors.append(
                f"{patch.path}: 受保护文件（{', '.join(state.protected_paths)}），"
                "不允许改动；需要覆盖新场景请改实现或在说明里写清理由"
            )
            continue
        result: ToolResult
        if patch.content is not None:
            result = await ctx.tools.call(
                "fs_write",
                {"path": patch.path, "content": patch.content},
                tool_ctx,
                phase=phase,
                step=state.step,
            )
            if not result.ok and result.code is ToolCode.DENIED and "已存在" in result.summary:
                if patch.edits:
                    result = await ctx.tools.call(
                        "fs_edit",
                        {
                            "path": patch.path,
                            "edits": [edit.model_dump() for edit in patch.edits],
                        },
                        tool_ctx,
                        phase=phase,
                        step=state.step,
                    )
                else:
                    result = await ctx.tools.call(
                        "fs_write",
                        {
                            "path": patch.path,
                            "content": patch.content,
                            "allow_overwrite": True,
                        },
                        tool_ctx,
                        phase=phase,
                        step=state.step,
                    )
        else:
            result = await ctx.tools.call(
                "fs_edit",
                {
                    "path": patch.path,
                    "edits": [edit.model_dump() for edit in patch.edits or []],
                },
                tool_ctx,
                phase=phase,
                step=state.step,
            )

        if result.ok:
            applied.append(patch.path)
        else:
            errors.append(f"{patch.path}: {result.summary}")

    return (not errors and bool(applied)), applied, errors
