"""往 store 里塞一些样例数据，方便手工调试。"""

from __future__ import annotations

from taskhub.service import TaskService


def main() -> None:
    service = TaskService()
    for index in range(1, 6):
        service.add(f"样例任务 {index}", tags=["demo"])
    print(f"seeded {len(service.list_tasks())} tasks")


if __name__ == "__main__":
    main()
