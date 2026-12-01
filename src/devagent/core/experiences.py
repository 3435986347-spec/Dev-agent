"""经验沉淀：把"这个错误是这样修好的"写下来，下次遇到同类问题先查。

为什么需要它：错误签名会重复出现在不同 run 里（尤其是同一门语言的同一类坑，
比如 pytest 的 pythonpath、Node 的 @types/node）。每次都从零推理既慢又浪费 token。

写入规则（防止污染）：
- **只有被验证过的修复才写**：`verified_by` 必须指向一次真实通过的 test_run；
- 只写"根因 + 修法"的结构化字段，不写整段对话；
- append-only JSONL，便于人工审计与回滚。
"""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path

import structlog
from pydantic import BaseModel, Field

log = structlog.get_logger(__name__)

DEFAULT_EXPERIENCE_FILE = Path("memory/experiences.jsonl")
MAX_INJECTED = 3


class Experience(BaseModel):
    id: str
    signature: str
    language: str | None = None
    root_cause: str
    fix: str
    verified_by: str
    run_id: str
    ts: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @staticmethod
    def make_id(signature: str, run_id: str) -> str:
        return hashlib.sha256(f"{signature}|{run_id}".encode()).hexdigest()[:12]


class ExperienceStore:
    def __init__(self, path: Path = DEFAULT_EXPERIENCE_FILE) -> None:
        self.path = path

    def append(self, experience: Experience) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(experience.model_dump_json() + "\n")

    def all(self) -> list[Experience]:
        if not self.path.exists():
            return []
        items: list[Experience] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                items.append(Experience.model_validate_json(line))
            except ValueError:
                log.warning("experience_line_invalid", path=str(self.path))
        return items

    @staticmethod
    def enabled() -> bool:
        """经验检索是否开启。`DEVAGENT_NO_EXPERIENCE=1` 时关闭（A/B 实验用）。

        只关"读"不关"写"：A/B 要比的是"注入经验有没有用"，
        而不是"要不要继续积累经验"。
        """
        return os.environ.get("DEVAGENT_NO_EXPERIENCE", "").strip() not in {"1", "true", "yes"}

    def search(
        self, *, signature: str, language: str | None = None, limit: int = MAX_INJECTED
    ) -> list[Experience]:
        """优先返回同签名；没有就返回同语言的其他经验（次优参考）。"""
        if not self.enabled():
            return []
        items = self.all()
        exact = [item for item in items if item.signature == signature]
        if exact:
            return exact[-limit:]
        if language:
            same_language = [item for item in items if item.language == language]
            return same_language[-limit:]
        return []


    def prune(
        self, *, max_entries: int = 200, max_per_signature: int = 2
    ) -> tuple[int, int]:
        """淘汰过期经验：每个签名只留最新几条，总量封顶。

        为什么需要：经验只写不删，跑得越多噪声越大，最后"参考经验"反而把模型带偏。
        保留策略是保守的——同签名留最新 2 条（足够看出修法是否换过），总量封顶 200 条。

        返回 (保留数, 丢弃数)。
        """
        items = self.all()
        if not items:
            return 0, 0

        by_signature: dict[str, list[Experience]] = {}
        for item in items:
            by_signature.setdefault(item.signature, []).append(item)

        kept: list[Experience] = []
        for group in by_signature.values():
            group.sort(key=lambda exp: exp.ts)
            kept.extend(group[-max_per_signature:])

        kept.sort(key=lambda exp: exp.ts)
        if len(kept) > max_entries:
            kept = kept[-max_entries:]

        dropped = len(items) - len(kept)
        if dropped:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                "\n".join(item.model_dump_json() for item in kept) + "\n",
                encoding="utf-8",
            )
            tmp.replace(self.path)
            log.info("experiences_pruned", kept=len(kept), dropped=dropped)
        return len(kept), dropped


def render_experiences(items: list[Experience]) -> str:
    """把经验渲染成提示词片段。空列表返回空串，不占上下文。"""
    if not items:
        return ""
    lines = ["## 历史经验（同类问题已验证的修法）", ""]
    for item in items:
        lines.append(f"- 签名：`{item.signature[:120]}`")
        lines.append(f"  - 根因：{item.root_cause}")
        lines.append(f"  - 修法：{item.fix}")
        lines.append(f"  - 验证：{item.verified_by}")
    return "\n".join(lines) + "\n"
