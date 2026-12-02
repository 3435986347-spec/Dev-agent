"""约束清单：把需求里的"不许做什么/必须满足什么"变成可逐条核对的条目。

为什么需要它：M8.3 的归因显示，`feature-in-repo-pagination` 的 3 次失败全是
"改了 Page 的构造参数"——不是不会写分页，而是**约束没有被逐条执行**。
自然语言需求里的"不要修改 tests/""不得改变公开签名""输出恰好为数字"这类句子，
如果只留在长文本里，模型和审查都容易漏。

这里做三件事：
1. plan 阶段从需求抽取约束（`Constraint`），编号 C1..Cn，落成 `constraints.json/md`；
2. implement 阶段把清单塞进简报，要求为覆盖到的约束写测试；
3. review 阶段逐条核对，违反即 blocker。

抽取失败时（例如 mock provider）从 `spec.md` 的验收标准兜底，不阻塞流程。
"""

from __future__ import annotations

import json
import re

from pydantic import BaseModel

from devagent.core.context import RunContext
from devagent.core.types import PlanTask

ARTIFACT_JSON = "constraints.json"
ARTIFACT_MD = "constraints.md"

# 需求里这些词出现，说明它是一条"约束"而不是"功能"
# 只有这些来源算硬约束
_HARD_SOURCES = ("需求", "验收")

_CONSTRAINT_HINTS = (
    "不要",
    "不得",
    "不能",
    "禁止",
    "必须",
    "只能",
    "恰好",
    "保持",
    "既有",
    "原有",
    "不允许",
    "不要修改",
)


class Constraint(BaseModel):
    id: str
    text: str
    source: str = ""

    @property
    def hard(self) -> bool:
        """硬约束 = 来自原始需求或验收标准。

        M8.3 实测：模型会把自己的"不做/假设/测试计划"也写成约束（例如"只允许改
        calc.py 与 README"），然后 review 拿它当 blocker，连开 7 轮无法收敛。
        这类软约束只能作为提示，不能阻断交付。
        """
        return any(word in self.source for word in _HARD_SOURCES)


def render_md(constraints: list[Constraint]) -> str:
    lines = [
        "# 约束清单（逐条可判定）",
        "",
        "| id | 约束 | 来源 |",
        "|---|---|---|",
    ]
    for item in constraints:
        lines.append(f"| {item.id} | {item.text} | {item.source or '-'} |")
    return "\n".join(lines) + "\n"


def fallback_from_spec(spec_md: str) -> list[Constraint]:
    """从 spec.md 的"验收标准"与"范围/不做"里兜底抽取。只在模型没给约束时用。"""
    constraints: list[Constraint] = []
    section = ""
    for line in spec_md.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        stripped = line.strip()
        if not stripped.startswith("- "):
            continue
        text = stripped[2:].strip()
        if not text or text.startswith("（"):
            continue
        if section in {"验收标准", "做", "不做"}:
            constraints.append(Constraint(id="", text=text, source=f"spec/{section}"))
    # 需求里带约束词的句子也算（从"原始需求"引用块里取）
    quoted = re.search(r"## 原始需求\n\n>(.+?)\n\n", spec_md, re.S)
    if quoted:
        for raw in quoted.group(1).splitlines():
            text = raw.strip().lstrip(">").strip()
            if any(hint in text for hint in _CONSTRAINT_HINTS) and len(text) <= 160:
                constraints.append(Constraint(id="", text=text, source="需求原文"))
    # 去重 + 编号
    seen: set[str] = set()
    unique: list[Constraint] = []
    for item in constraints:
        if item.text in seen:
            continue
        seen.add(item.text)
        unique.append(item.model_copy(update={"id": f"C{len(unique) + 1}"}))
    return unique


def split_hard_soft(
    constraints: list[Constraint],
) -> tuple[list[Constraint], list[Constraint]]:
    hard = [item for item in constraints if item.hard]
    soft = [item for item in constraints if not item.hard]
    return hard, soft


def validate(tasks: list[PlanTask], constraints: list[Constraint]) -> str | None:
    """检查约束是否被计划覆盖。返回错误信息或 None。"""
    if not constraints:
        return None
    known = {item.id for item in constraints}
    covered: set[str] = set()
    for task in tasks:
        unknown = [cid for cid in task.covers if cid not in known]
        if unknown:
            return f"{task.id} 引用了不存在的约束 {unknown}（可用：{sorted(known)}）"
        covered.update(task.covers)
    missing = sorted(known - covered)
    if missing:
        texts = {item.id: item.text for item in constraints}
        detail = "；".join(f"{cid}={texts[cid][:40]}" for cid in missing)
        return f"以下约束没有任何任务负责：{detail}"
    return None


def load(ctx: RunContext) -> list[Constraint]:
    raw = ctx.read_artifact(ARTIFACT_JSON)
    if not raw:
        return []
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return []
    out: list[Constraint] = []
    for item in payload if isinstance(payload, list) else []:
        try:
            out.append(Constraint.model_validate(item))
        except ValueError:
            continue
    return out


def block(ctx: RunContext, *, task_id: str | None = None) -> str:
    """给 implement / review 的简报块。task_id 给定时标出本任务负责的条目。"""
    constraints = load(ctx)
    if not constraints:
        return ""
    lines = ["## 约束清单（硬约束违反即 blocker；软约束只提示）", ""]
    for item in constraints:
        level = "硬约束" if item.hard else "软约束"
        lines.append(
            f"- `{item.id}` [{level}] {item.text}"
            + (f"（来源：{item.source}）" if item.source else "")
        )
    lines.append("")
    lines.append(
        "要求：为每条**硬约束**写至少一个可执行断言；做不到的在 notes 里说明原因，不要沉默跳过。"
        "软约束（来自计划/假设）不阻断交付，只在报告里说明。"
    )
    lines.append("")
    return "\n".join(lines)


def owned_by(tasks: list[PlanTask], task_id: str) -> list[str]:
    for task in tasks:
        if task.id == task_id:
            return list(task.covers)
    return []
