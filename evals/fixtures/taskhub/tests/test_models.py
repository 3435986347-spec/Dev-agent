from taskhub.models import Page, Task


def test_task_defaults() -> None:
    task = Task(id=1, title="写周报")
    assert task.status == "open"
    assert task.tags == []


def test_page_has_next() -> None:
    assert Page(items=[], total=25, page=2, page_size=10).has_next is True
    assert Page(items=[], total=25, page=3, page_size=10).has_next is False
