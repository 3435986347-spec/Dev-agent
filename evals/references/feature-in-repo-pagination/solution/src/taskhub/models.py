"""数据模型。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass
class Task:
    id: int
    title: str
    status: str = "open"
    tags: list[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class Page:
    """一页结果。"""

    items: list[Task]
    total: int
    page: int
    page_size: int

    @property
    def has_next(self) -> bool:
        return self.page * self.page_size < self.total

    def __len__(self) -> int:
        """本页元素个数（即 len(self.items)）。"""
        return len(self.items)

    def __iter__(self) -> Iterator[Task]:
        """按 items 顺序迭代本页元素。"""
        return iter(self.items)
