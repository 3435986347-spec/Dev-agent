"""服务层：把存储与过滤组合成对外的用例。"""

from __future__ import annotations

from taskhub.filters import filter_tasks
from taskhub.models import Page, Task
from taskhub.store import InMemoryStore


class TaskService:
    def __init__(self, store: InMemoryStore | None = None) -> None:
        self.store = store or InMemoryStore()

    def add(self, title: str, *, tags: list[str] | None = None) -> Task:
        return self.store.add(title, tags=tags)

    def list_tasks(
        self,
        *,
        page: int = 1,
        page_size: int = 10,
        status: str | None = None,
        tag: str | None = None,
        keyword: str | None = None,
    ) -> Page:
        """按过滤条件列出任务，并分页返回 :class:`Page`。

        过滤（status/tag/keyword）先于分页生效：``total`` 是过滤后的总数，
        ``items`` 是过滤结果中当前页的切片（顺序与底层存储一致）。
        页码从 1 开始；越界页返回空的 ``items``，``total`` 仍是过滤后总数。
        ``has_next`` 恒为 ``page * page_size < total``。

        :raises ValueError: ``page < 1`` 或 ``page_size < 1``。
        """
        if page < 1:
            raise ValueError(f"page must be >= 1, got {page!r}")
        if page_size < 1:
            raise ValueError(f"page_size must be >= 1, got {page_size!r}")

        filtered = filter_tasks(
            self.store.all(),
            status=status,
            tag=tag,
            keyword=keyword,
        )
        total = len(filtered)
        start = (page - 1) * page_size
        items = filtered[start : start + page_size]
        return Page(items=items, total=total, page=page, page_size=page_size)

    def close(self, task_id: int) -> Task | None:
        task = self.store.get(task_id)
        if task is None:
            return None
        task.status = "done"
        return task
