import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _helper import expect, main, run


def check(ws):
    program = """
from taskhub.service import TaskService

service = TaskService()
for index in range(1, 26):
    status = "open" if index % 2 else "done"
    service.add(f"task-{index}", tags=["work" if index % 3 == 0 else "life"])
    # 直接改状态，避免依赖 close 的签名
    service.store.get(index).status = status

first = service.list_tasks(page=1, page_size=10)
assert len(first.items) == 10, len(first.items)
assert first.total == 25, first.total
assert first.has_next is True
assert [t.id for t in first.items] == list(range(1, 11))

third = service.list_tasks(page=3, page_size=10)
assert len(third.items) == 5, len(third.items)
assert third.has_next is False

filtered = service.list_tasks(page=1, page_size=10, status="open")
assert filtered.total == 13, filtered.total
assert all(t.status == "open" for t in filtered.items)

tagged = service.list_tasks(page=1, page_size=100, tag="work")
assert all("work" in t.tags for t in tagged.items)
assert tagged.total == 8, tagged.total

combined = service.list_tasks(page=2, page_size=5, status="open", tag="work")
assert all(t.status == "open" and "work" in t.tags for t in combined.items)
print("OK")
"""
    result = run(ws, ["uv", "run", "--no-sync", "python", "-c", program])
    expect(result.returncode == 0, f"分页/过滤行为不符: {result.stderr[-600:]}")
    expect("OK" in result.stdout, f"没有输出 OK: {result.stdout[-200:]}")


main(check)
