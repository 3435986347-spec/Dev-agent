"""服务层：把存储与过滤组合成对外的用例。"""

from __future__ import annotations

from taskhub.filters import filter_tasks
from taskhub.models import Task
from taskhub.store import InMemoryStore


class TaskService:
    def __init__(self, store: InMemoryStore | None = None) -> None:
        self.store = store or InMemoryStore()

    def add(self, title: str, *, tags: list[str] | None = None) -> Task:
        return self.store.add(title, tags=tags)

    def list_tasks(
        self,
        *,
        status: str | None = None,
        tag: str | None = None,
        keyword: str | None = None,
    ) -> list[Task]:
        """列出任务。当前返回全部匹配项（没有分页）。"""
        return filter_tasks(self.store.all(), status=status, tag=tag, keyword=keyword)

    def close(self, task_id: int) -> Task | None:
        task = self.store.get(task_id)
        if task is None:
            return None
        task.status = "done"
        return task
