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

    def search(
        self, *, signature: str, language: str | None = None, limit: int = MAX_INJECTED
    ) -> list[Experience]:
        """优先返回同签名；没有就返回同语言的其他经验（次优参考）。"""
        items = self.all()
        exact = [item for item in items if item.signature == signature]
        if exact:
            return exact[-limit:]
        if language:
            same_language = [item for item in items if item.language == language]
            return same_language[-limit:]
        return []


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
