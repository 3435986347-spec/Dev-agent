"""仓库地图：给模型一张"这个仓库有什么"的紧凑索引。

原则：**不把整个代码库塞进上下文**。
- 只给路径 + 符号名，不给文件内容；
- 按目录深度与文件类型加权排序，重要的排前面；
- 有硬预算，超了就先砍测试与文档。

Python 用标准库 `ast` 精确提取；其他语言在 M4 接 tree-sitter 之前先按
"文件名 + 首行注释"降级，且不假装准确（输出里标注 `?`）。
"""

from __future__ import annotations

import ast
from pathlib import Path

from devagent.core.state import IGNORED_DIRS

_TEXT_SUFFIXES = frozenset(
    {
        ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rs", ".c", ".h",
        ".cpp", ".hpp", ".cs", ".sh", ".sql", ".md", ".toml", ".yaml", ".yml",
        ".json", ".txt", ".html", ".css", ".cfg", ".ini",
    }
)
_WEIGHT = {"src": 0, "app": 0, "lib": 0, "tests": 3, "test": 3, "docs": 4, "": 2}
MAX_FILE_BYTES = 200_000


def _python_symbols(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, OSError, ValueError):
        return []
    symbols: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [
                n.name
                for n in node.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            ellipsis = "…" if len(methods) > 4 else ""
            joined = ", ".join(methods[:4])
            suffix = f"({joined}{ellipsis})" if methods else ""
            symbols.append(f"class {node.name}{suffix}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in node.args.args][:3]
            symbols.append(f"def {node.name}({', '.join(args)})")
    return symbols[:8]


def _other_symbols(path: Path) -> list[str]:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for _ in range(5):
                line = fh.readline()
                stripped = line.strip()
                if stripped and not stripped.startswith(("//", "#", "/*", "*")):
                    return [stripped[:60] + "?"]
    except OSError:
        return []
    return []


def _rank(relative: Path) -> tuple[int, int, str]:
    top = relative.parts[0] if len(relative.parts) > 1 else ""
    depth = len(relative.parts)
    return (_WEIGHT.get(top, 1), depth, relative.as_posix())


def build_repomap(
    root: Path, *, max_chars: int = 6000, max_files: int = 150
) -> str:
    if not root.exists():
        return "(工作区为空)"
    candidates: list[Path] = []
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if any(part in IGNORED_DIRS for part in rel.parts):
            continue
        if not path.is_file() or path.is_symlink():
            continue
        if path.suffix.lower() not in _TEXT_SUFFIXES:
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
        except OSError:
            continue
        candidates.append(rel)

    candidates.sort(key=_rank)
    lines: list[str] = []
    used = 0
    for rel in candidates[:max_files]:
        absolute = root / rel
        symbols = _python_symbols(absolute) if rel.suffix == ".py" else _other_symbols(absolute)
        line = rel.as_posix()
        if symbols:
            line += "  " + ", ".join(symbols)
        if used + len(line) + 1 > max_chars:
            lines.append(f"…（还有 {len(candidates) - len(lines)} 个文件未列出）")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines) if lines else "(工作区为空)"
