"""命令行入口。"""

from __future__ import annotations

import argparse
import sys

from taskhub.service import TaskService

# CLI 的 list/stats 需要一次看到全部任务，显式传足够大的 page_size，
# 避免落回 list_tasks 默认 page_size=10 造成展示与统计截断。
_FULL_PAGE_SIZE = 1_000_000


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="taskhub", description="小型任务管理工具")
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", help="新增任务")
    add.add_argument("title")
    add.add_argument("--tag", action="append", default=[])

    listing = sub.add_parser("list", help="列出任务")
    listing.add_argument("--status")
    listing.add_argument("--tag")

    sub.add_parser("stats", help="统计")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    service = TaskService()

    if args.command == "add":
        task = service.add(args.title, tags=args.tag)
        print(f"#{task.id} {task.title}")
        return 0

    if args.command == "list":
        tasks = service.list_tasks(
            status=args.status, tag=args.tag, page_size=_FULL_PAGE_SIZE
        )
        for task in tasks:
            print(f"#{task.id} [{task.status}] {task.title}")
        return 0

    if args.command == "stats":
        tasks = service.list_tasks(page_size=_FULL_PAGE_SIZE)
        done = sum(1 for task in tasks if task.status == "done")
        print(f"total={len(tasks)} done={done} open={len(tasks) - done}")
        return 0

    print("unknown command", file=sys.stderr)
    return 2
