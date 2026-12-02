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
    """按 ``status`` / ``tag`` / ``keyword`` 组合过滤任务。

    任一参数为 ``None`` 或空字符串时该维度不过滤；``tag`` 按
    ``task.tags`` 精确包含匹配；``keyword`` 在 ``task.title`` 上做
    大小写不敏感子串匹配。各维度之间是「与」关系，结果保持输入顺序。
    """
    result = list(tasks)
    if status:
        result = [task for task in result if task.status == status]
    if tag:
        result = [task for task in result if tag in task.tags]
    if keyword:
        lowered = keyword.lower()
        result = [task for task in result if lowered in task.title.lower()]
    return result
