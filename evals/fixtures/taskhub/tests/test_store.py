from taskhub.store import InMemoryStore


def test_add_assigns_incrementing_ids() -> None:
    store = InMemoryStore()
    assert store.add("a").id == 1
    assert store.add("b").id == 2


def test_all_is_sorted_by_id() -> None:
    store = InMemoryStore()
    store.add("a")
    store.add("b")
    assert [task.id for task in store.all()] == [1, 2]


def test_delete() -> None:
    store = InMemoryStore()
    task = store.add("a")
    assert store.delete(task.id) is True
    assert store.delete(task.id) is False
    assert len(store) == 0
