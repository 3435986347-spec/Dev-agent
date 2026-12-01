from taskhub.service import TaskService


def test_list_tasks_returns_everything_by_default() -> None:
    service = TaskService()
    service.add("a")
    service.add("b")
    assert len(service.list_tasks()) == 2


def test_list_tasks_filters_by_status() -> None:
    service = TaskService()
    first = service.add("a")
    service.add("b")
    service.close(first.id)
    assert [task.id for task in service.list_tasks(status="done")] == [first.id]


def test_close_missing_returns_none() -> None:
    assert TaskService().close(999) is None
