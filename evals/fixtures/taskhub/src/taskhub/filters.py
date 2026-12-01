"""过滤：纯函数，便于单测。"""

from __future__ import annotations

from collections.abc import Iterable

from taskhub.models import Task


def filter_tasks(
    tasks: Iterable[Task],
    *,
    status: str | None = None,
    tag: str | None = None,
    keyword: str | None = None,
) -> list[Task]:
    result = list(tasks)
    if status is not None:
        result = [task for task in result if task.status == status]
    if tag is not None:
        result = [task for task in result if tag in task.tags]
    if keyword is not None:
        lowered = keyword.lower()
        result = [task for task in result if lowered in task.title.lower()]
    return result
