"""代码检索：文本搜索 + 符号搜索。

两个后端：
- `ripgrep`（若已安装）：快，但本机没有；
- 纯 Python：够用，遵守忽略规则，跳过二进制与大文件。

符号搜索对 Python 用 `ast`（精确），其他语言用正则（标注 `degraded=true`），
不假装能解析所有语言 —— 真正的多语言符号解析在 M4 接 tree-sitter。
"""

from __future__ import annotations

import ast
import re
import shutil
from pathlib import Path
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from devagent.core.state import IGNORED_DIRS
from devagent.core.types import Danger, ToolCode, ToolResult
from devagent.sandbox.base import SandboxError
from devagent.sandbox.pathguard import resolve_in_workspace
from devagent.tools.base import BaseTool, ToolContext

MAX_FILE_BYTES = 1_000_000
_TEXT_SUFFIXES = frozenset(
    {
        ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rs", ".c", ".h",
        ".cpp", ".hpp", ".cs", ".sh", ".sql", ".md", ".toml", ".yaml", ".yml",
        ".json", ".txt", ".html", ".css", ".ini", ".cfg",
    }
)


def _iter_text_files(root: Path, glob: str | None = None) -> list[Path]:
    files: list[Path] = []
    for path in root.rglob(glob or "*"):
        relative = path.relative_to(root)
        if any(part in IGNORED_DIRS or part.startswith(".") for part in relative.parts):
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
        files.append(path)
    return sorted(files)


def _is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return b"\x00" in handle.read(4096)
    except OSError:
        return True


class SearchTextArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str = Field(description="正则表达式")
    glob: str | None = Field(default=None, description="文件名过滤，如 *.py")
    max_results: int = Field(default=50, ge=1, le=200)
    context: int = Field(default=0, ge=0, le=5, description="每条命中前后附带的上下文行数")
    case_sensitive: bool = Field(default=False)


class SearchText(BaseTool):
    name: ClassVar[str] = "search_text"
    description: ClassVar[str] = (
        "在工作区内按正则搜索文本。有 ripgrep 时优先用，否则用内置实现（同样遵守忽略规则）"
    )
    Args = SearchTextArgs
    timeout_s = 60.0
    danger = Danger.SAFE

    async def __call__(self, args: SearchTextArgs, ctx: ToolContext) -> ToolResult:
        flags = 0 if args.case_sensitive else re.IGNORECASE
        try:
            regex = re.compile(args.pattern, flags)
        except re.error as exc:
            return self.fail(ToolCode.INVALID_ARGS, f"正则表达式非法: {exc}")

        if shutil.which("rg") and ctx.sandbox is not None:
            result = await self._run_rg(args, ctx)
            if result is not None:
                return result

        return self._run_python(args, regex, ctx)

    # ------------------------------------------------------------------ #
    async def _run_rg(self, args: SearchTextArgs, ctx: ToolContext) -> ToolResult | None:
        parts = ["rg", "-n", "--no-heading", "--color", "never"]
        if not args.case_sensitive:
            parts.append("-i")
        if args.context:
            parts.extend(["-C", str(args.context)])
        parts.extend(["-m", str(args.max_results), "-e", _quote(args.pattern)])
        if args.glob:
            parts.extend(["--glob", _quote(args.glob)])
        parts.append(".")

        try:
            result = await ctx.sandbox.exec(" ".join(parts), timeout_s=30.0)  # type: ignore[union-attr]
        except SandboxError:
            return None
        if result.exit_code not in (0, 1):
            return None

        matches = _parse_rg_output(result.stdout, args.max_results)
        return self._ok(matches, engine="rg", truncated=result.truncated)

    def _run_python(
        self, args: SearchTextArgs, regex: re.Pattern[str], ctx: ToolContext
    ) -> ToolResult:
        root = ctx.workspace.resolve()
        matches: list[dict[str, object]] = []
        truncated = False

        for path in _iter_text_files(root, args.glob):
            if len(matches) >= args.max_results:
                truncated = True
                break
            if _is_binary(path):
                continue
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            relative = path.relative_to(root).as_posix()
            for index, line in enumerate(lines):
                if len(matches) >= args.max_results:
                    truncated = True
                    break
                if not regex.search(line):
                    continue
                start = max(0, index - args.context)
                end = min(len(lines), index + args.context + 1)
                matches.append(
                    {
                        "path": relative,
                        "line": index + 1,
                        "text": line.strip()[:300],
                        "context": [item.strip()[:300] for item in lines[start:end]],
                    }
                )
        return self._ok(matches, engine="python", truncated=truncated)

    def _ok(
        self, matches: list[dict[str, object]], *, engine: str, truncated: bool
    ) -> ToolResult:
        stdout = "\n".join(
            f"{item['path']}:{item['line']}: {item['text']}" for item in matches
        )
        return ToolResult(
            ok=True,
            code=ToolCode.OK,
            summary=f"{len(matches)} 处命中（{engine}）",
            stdout=stdout,
            truncated=truncated,
            data={"matches": matches, "count": len(matches), "engine": engine},
        )


def _quote(text: str) -> str:
    return '"' + text.replace('"', '\\"') + '"'


def _parse_rg_output(stdout: str, limit: int) -> list[dict[str, object]]:
    matches: list[dict[str, object]] = []
    for line in stdout.splitlines():
        if len(matches) >= limit:
            break
        parts = line.split(":", 2)
        if len(parts) < 3 or not parts[1].isdigit():
            continue
        matches.append(
            {"path": parts[0], "line": int(parts[1]), "text": parts[2].strip()[:300]}
        )
    return matches


# --------------------------------------------------------------------------- #
# 符号搜索
# --------------------------------------------------------------------------- #
class SearchSymbolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="符号名（子串匹配，不区分大小写）")
    kind: Literal["any", "function", "class"] = "any"
    path: str = Field(default=".", description="相对工作区的搜索根目录")
    max_results: int = Field(default=50, ge=1, le=200)


_REGEX_SYMBOL = re.compile(
    r"^\s*(?:export\s+)?(?:public|private|protected|static|async|final|abstract\s+)*"
    r"(def|class|function|func|fn|struct|interface|enum|type)\s+(\w+)"
)


class SearchSymbol(BaseTool):
    name: ClassVar[str] = "search_symbol"
    description: ClassVar[str] = (
        "按名字搜索函数/类定义。Python 用 ast 精确解析；其他语言用正则（结果标 degraded）"
    )
    Args = SearchSymbolArgs
    timeout_s = 60.0
    danger = Danger.SAFE

    async def __call__(self, args: SearchSymbolArgs, ctx: ToolContext) -> ToolResult:
        try:
            root = resolve_in_workspace(ctx.workspace, args.path)
        except Exception as exc:  # noqa: BLE001
            return self.fail(ToolCode.DENIED, str(exc))
        if not root.exists():
            return self.fail(ToolCode.NOT_FOUND, f"目录不存在: {args.path}")

        needle = args.name.lower()
        matches: list[dict[str, object]] = []
        degraded = False

        for path in _iter_text_files(root):
            if len(matches) >= args.max_results:
                break
            relative = path.relative_to(ctx.workspace.resolve()).as_posix()
            if path.suffix == ".py":
                matches.extend(self._python_symbols(path, relative, needle, args.kind))
            else:
                degraded = True
                matches.extend(self._regex_symbols(path, relative, needle, args.kind))

        matches = matches[: args.max_results]
        stdout = "\n".join(
            f"{item['path']}:{item['line']}: {item['kind']} {item['name']}"
            for item in matches
        )
        return ToolResult(
            ok=True,
            code=ToolCode.OK,
            summary=(
                f"{len(matches)} 个符号"
                + ("（非 Python 部分为正则近似）" if degraded else "")
            ),
            stdout=stdout,
            data={"matches": matches, "count": len(matches), "degraded": degraded},
        )

    @staticmethod
    def _python_symbols(
        path: Path, relative: str, needle: str, kind: str
    ) -> list[dict[str, object]]:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError, ValueError):
            return []
        found: list[dict[str, object]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                node_kind = "class"
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                node_kind = "function"
            else:
                continue
            if kind != "any" and node_kind != kind:
                continue
            if needle not in node.name.lower():
                continue
            found.append(
                {
                    "path": relative,
                    "line": node.lineno,
                    "name": node.name,
                    "kind": node_kind,
                }
            )
        return found

    @staticmethod
    def _regex_symbols(
        path: Path, relative: str, needle: str, kind: str
    ) -> list[dict[str, object]]:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        found: list[dict[str, object]] = []
        for index, line in enumerate(lines, start=1):
            match = _REGEX_SYMBOL.match(line)
            if not match:
                continue
            keyword, name = match.group(1), match.group(2)
            is_type = keyword in {"class", "struct", "interface", "enum"}
            node_kind = "class" if is_type else "function"
            if kind != "any" and node_kind != kind:
                continue
            if needle not in name.lower():
                continue
            found.append(
                {"path": relative, "line": index, "name": name, "kind": node_kind}
            )
        return found
