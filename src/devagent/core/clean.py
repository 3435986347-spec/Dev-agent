"""清理计划：只算"能删什么、占多大"，删不删由调用方决定。

安全边界写死在这里，不靠调用方自觉：
1. 只处理 `runs_dir` 下的**一级子目录**（一个运行一个目录）；
2. 以及可选的 `evals/results/*.json`（保留 `latest.json`）；
3. 解析后的路径必须仍在目标根目录内——符号链接指到外面一律跳过；
4. `runs_dir` 本身是家目录、根目录或不存在时直接拒绝。

默认是 dry-run：`plan_cleanup` 只读元数据，不写不删。真正的删除只在 `execute()`。
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

RESULTS_DIR = Path("evals/results")


@dataclass
class CleanEntry:
    path: Path
    size: int
    reason: str


@dataclass
class CleanPlan:
    root: Path
    entries: list[CleanEntry] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def total_size(self) -> int:
        return sum(entry.size for entry in self.entries)

    def execute(self) -> tuple[int, int, list[str]]:
        """执行删除。返回 (删除项数, 释放字节数, 错误列表)。"""
        removed = 0
        freed = 0
        errors: list[str] = []
        for entry in self.entries:
            try:
                _assert_inside(self.root, entry.path)
                if entry.path.is_symlink() or entry.path.is_file():
                    entry.path.unlink()
                else:
                    shutil.rmtree(entry.path)
            except OSError as exc:
                errors.append(f"{entry.path}: {exc}")
                continue
            except ValueError as exc:
                errors.append(str(exc))
                continue
            removed += 1
            freed += entry.size
        return removed, freed, errors


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f}{unit}" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1024
    return f"{value:.1f}GB"


def _dir_size(path: Path) -> int:
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file() and not item.is_symlink():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def _assert_inside(root: Path, target: Path) -> None:
    resolved_root = root.resolve()
    resolved = target.resolve()
    if resolved == resolved_root or resolved_root not in resolved.parents:
        raise ValueError(f"拒绝删除根目录之外的路径：{target}")


def plan_cleanup(
    runs_dir: Path = Path("runs"),
    *,
    keep_last: int = 0,
    include_results: bool = False,
    results_dir: Path = RESULTS_DIR,
) -> CleanPlan:
    root = runs_dir.expanduser()
    home = Path.home().resolve()
    if not root.is_dir():
        return CleanPlan(root=root, errors=[f"{root} 不存在"])
    if root.resolve() in {home, Path("/")}:
        return CleanPlan(root=root, errors=[f"拒绝清理 {root}：这是家目录或根目录"])

    plan = CleanPlan(root=root)
    runs = sorted(
        (item for item in root.iterdir() if item.is_dir() and not item.is_symlink()),
        key=lambda item: item.name,
        reverse=True,
    )
    for index, item in enumerate(runs):
        if index < keep_last:
            continue
        plan.entries.append(
            CleanEntry(path=item, size=_dir_size(item), reason="运行目录")
        )

    if include_results and results_dir.is_dir():
        for item in sorted(results_dir.glob("*.json")):
            if item.name == "latest.json":
                continue
            plan.entries.append(
                CleanEntry(path=item, size=item.stat().st_size, reason="历史评测结果")
            )
    return plan


__all__ = ["CleanEntry", "CleanPlan", "human_size", "plan_cleanup"]
