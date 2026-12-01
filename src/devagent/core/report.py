"""运行结束后的报告生成。

为什么单独一个模块：
- 报告描述的是**整次运行**，不属于任何一个阶段；
- 失败/阻塞的运行同样需要报告（要能说清卡在哪）；
- 只有在终态才能写出正确的 `status`，所以由状态机在收尾时调用。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from devagent.core.state import StateStore
from devagent.core.types import RunState

DOD_KEYS: tuple[str, ...] = ("install", "build", "test", "run", "readme")


def build_stats(state: RunState) -> dict[str, Any]:
    finished = state.finished_at or datetime.now(UTC)
    return {
        "run_id": state.run_id,
        "status": state.phase.value,
        "mode": state.mode.value,
        "requirement": state.requirement,
        "steps": state.step,
        "wall_clock_s": round((finished - state.created_at).total_seconds(), 1),
        "tokens": {
            "prompt": state.usage.prompt_tokens,
            "completion": state.usage.completion_tokens,
            "cached": state.usage.cached_tokens,
            "total": state.usage.total_tokens,
        },
        "cost_usd": round(state.usage.cost_usd, 6),
        "cost_known": state.usage.cost_known,
        "reasoning_tokens": state.usage.reasoning_tokens,
        "llm_calls": state.usage.calls,
        "fix_rounds": state.fix_round,
        "language": state.language,
        "tasks": [{"id": t.id, "title": t.title, "status": t.status} for t in state.plan],
        "dod": state.dod,
        "last_error": state.last_error,
        "finished_at": finished.isoformat(),
    }


def _mark(value: bool | None) -> str:
    if value is True:
        return "通过"
    if value is False:
        return "**未通过**"
    return "未验证"


def render_report(state: RunState, stats: dict[str, Any]) -> str:
    dry_run = state.mode.value == "dry-run"
    tasks = stats.get("tasks") or []
    task_rows = "\n".join(
        f"| {item['id']} | {item['title']} | {item['status']} |"
        for item in tasks
        if isinstance(item, dict)
    ) or "| - | - | - |"
    dod_rows = "\n".join(
        f"| {key} | {_mark(state.dod.get(key))} |" for key in DOD_KEYS
    ) or "| - | - |"

    mode_note = (
        "\n> **本次为 dry-run**：shell / 测试 / git 均为模拟，"
        "构建与测试**未真实执行**。DoD 中的「未验证」不代表通过。\n"
        if dry_run
        else ""
    )
    error_note = (
        f"\n## 卡点\n\n> {stats['last_error']}\n" if stats.get("last_error") else ""
    )
    cost_line = (
        f"${stats['cost_usd']}"
        if stats.get("cost_known")
        else "未统计（模型价目未知，见 config/pricing.yaml）"
    )
    tokens = stats["tokens"]
    token_line = (
        f"{tokens['total']}（prompt {tokens['prompt']} / completion {tokens['completion']}"
        f" / cached {tokens['cached']}）"
    )
    return (
        f"# 交付报告：{state.run_id}\n"
        f"{mode_note}\n"
        f"## 需求\n\n> {state.requirement.strip()}\n\n"
        f"## 结果\n\n"
        f"- 状态：**{stats['status']}**\n"
        f"- 模式：{stats['mode']}\n"
        f"- 步数：{stats['steps']}\n"
        f"- 耗时：{stats['wall_clock_s']}s\n"
        f"- tokens：{token_line}\n"
        f"- 成本：{cost_line}\n"
        f"- LLM 调用：{stats['llm_calls']} 次\n"
        f"- 修复轮次：{stats['fix_rounds']}/{state.budget.max_fix_rounds}\n"
        f"{error_note}\n"
        f"## 任务\n\n| id | 标题 | 状态 |\n|---|---|---|\n{task_rows}\n\n"
        f"## 完成定义（DoD）\n\n| 项 | 结果 |\n|---|---|\n{dod_rows}\n\n"
        f"## 产物\n\n"
        f"- 规格：`artifacts/spec.md`\n"
        f"- 设计：`artifacts/design.md`\n"
        f"- 计划：`artifacts/plan.md`\n"
        f"- 验证：`artifacts/verify.json`\n"
        f"- 审查：`artifacts/review.json`\n"
        f"- DoD：`artifacts/dod.json`\n"
        f"- 项目：`workspace/`\n"
    )


def write_final_report(store: StateStore, state: RunState) -> None:
    stats = build_stats(state)
    store.write_artifact("deliverable.json", json.dumps(stats, ensure_ascii=False, indent=2))
    store.write_artifact("report.md", render_report(state, stats))


def report_path(store: StateStore) -> Path:
    return store.artifact("report.md")
