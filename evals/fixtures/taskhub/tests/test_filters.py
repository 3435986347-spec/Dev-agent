from taskhub.filters import filter_tasks
from taskhub.models import Task


def _tasks() -> list[Task]:
    return [
        Task(id=1, title="写周报", status="open", tags=["work"]),
        Task(id=2, title="买牛奶", status="done", tags=["life"]),
        Task(id=3, title="写月报", status="open", tags=["work"]),
    ]


def test_filter_by_status() -> None:
    assert [task.id for task in filter_tasks(_tasks(), status="open")] == [1, 3]


def test_filter_by_tag() -> None:
    assert [task.id for task in filter_tasks(_tasks(), tag="life")] == [2]


def test_filter_by_keyword_is_case_insensitive() -> None:
    tasks = [Task(id=1, title="Write Report")]
    assert filter_tasks(tasks, keyword="write")
