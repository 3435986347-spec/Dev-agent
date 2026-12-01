"""内存存储。线程安全不在本库的范围内。"""

from __future__ import annotations

from taskhub.models import Task


class InMemoryStore:
    def __init__(self) -> None:
        self._items: dict[int, Task] = {}
        self._next_id = 1

    def add(self, title: str, *, status: str = "open", tags: list[str] | None = None) -> Task:
        task = Task(id=self._next_id, title=title, status=status, tags=list(tags or []))
        self._items[task.id] = task
        self._next_id += 1
        return task

    def get(self, task_id: int) -> Task | None:
        return self._items.get(task_id)

    def all(self) -> list[Task]:
        return [self._items[key] for key in sorted(self._items)]

    def delete(self, task_id: int) -> bool:
        return self._items.pop(task_id, None) is not None

    def __len__(self) -> int:
        return len(self._items)
