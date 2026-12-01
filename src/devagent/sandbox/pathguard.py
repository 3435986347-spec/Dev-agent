"""路径守卫：把一切路径收敛到工作区内。

规则（按顺序，任一条命中即拒绝）：
1. 空路径；
2. 绝对路径；
3. 含 `..` 段；
4. `resolve()` 之后（会跟随软链接）不在工作区根下。

第 4 条是关键：只做字符串前缀比较会被 `link -> /etc` 绕过。
"""

from __future__ import annotations

from pathlib import Path

from devagent.errors import PathEscapeError


def resolve_in_workspace(workspace: Path, relative: str) -> Path:
    if not relative or not relative.strip():
        raise PathEscapeError("路径为空")
    candidate = Path(relative)
    if candidate.is_absolute():
        raise PathEscapeError(f"不允许绝对路径: {relative}")
    if any(part == ".." for part in candidate.parts):
        raise PathEscapeError(f"不允许包含 '..': {relative}")

    root = workspace.resolve()
    target = (root / candidate).resolve()
    if not target.is_relative_to(root):
        raise PathEscapeError(f"路径逃出工作区: {relative}")
    return target


def is_inside(workspace: Path, path: Path) -> bool:
    try:
        return path.resolve().is_relative_to(workspace.resolve())
    except OSError:
        return False
