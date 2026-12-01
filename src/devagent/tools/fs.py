"""文件工具：读、写、精确补丁、列目录。

设计要点：
- 所有路径先过 `resolve_path`：绝对路径、`..`、指向外部的软链接一律拒绝；
- `fs_write` 只允许新建文件，已存在必须走 `fs_edit`，逼模型做精确修改；
- `fs_edit` 要求 `old` 唯一匹配，并把候选行号回给模型，避免"改错地方还静默成功"；
- 写盘一律 tmp + `os.replace`，避免留下半截文件。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from devagent.core.state import IGNORED_DIRS
from devagent.core.types import Danger, ToolCode, ToolResult
from devagent.errors import PathEscapeError
from devagent.tools.base import BaseTool, ToolContext

MAX_READ_LINES = 2000
MAX_LIST_ENTRIES = 500
MAX_WRITE_BYTES = 512 * 1024


def resolve_path(workspace: Path, rel: str) -> Path:
    """把相对路径收敛到工作区内。任何越界都抛 PathEscapeError。"""
    if not rel or not rel.strip():
        raise PathEscapeError("路径为空")
    candidate = Path(rel)
    if candidate.is_absolute():
        raise PathEscapeError(f"不允许绝对路径: {rel}")
    if any(part == ".." for part in candidate.parts):
        raise PathEscapeError(f"不允许包含 '..': {rel}")
    root = workspace.resolve()
    target = (root / candidate).resolve()
    if not target.is_relative_to(root):
        raise PathEscapeError(f"路径逃出工作区: {rel}")
    return target


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".devagent.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class FsReadArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(description="相对工作区的文件路径，例如 src/app/main.py")
    start_line: int | None = Field(default=None, ge=1, description="起始行，1-based，含")
    end_line: int | None = Field(default=None, ge=1, description="结束行，含")


class FsRead(BaseTool):
    name: ClassVar[str] = "fs_read"
    description: ClassVar[str] = (
        "读取工作区内文件的一段内容，返回内容与 sha256（后续编辑用于防陈旧写）"
    )
    Args = FsReadArgs
    timeout_s = 10.0
    danger = Danger.SAFE

    async def __call__(self, args: FsReadArgs, ctx: ToolContext) -> ToolResult:
        try:
            path = resolve_path(ctx.workspace, args.path)
        except PathEscapeError as exc:
            return self.fail(ToolCode.DENIED, str(exc))
        if not path.exists():
            return self.fail(ToolCode.NOT_FOUND, f"文件不存在: {args.path}")
        if not path.is_file():
            return self.fail(ToolCode.INVALID_ARGS, f"不是文件: {args.path}")

        raw = path.read_bytes()
        if b"\x00" in raw[:8192]:
            return self.fail(ToolCode.DENIED, f"疑似二进制文件，拒绝读取: {args.path}")

        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        total = len(lines)
        start = (args.start_line or 1) - 1
        end = args.end_line or total
        truncated = False
        if end - start > MAX_READ_LINES:
            end = start + MAX_READ_LINES
            truncated = True
        start = max(0, min(start, total))
        end = max(start, min(end, total))
        chunk = "\n".join(lines[start:end])

        return self.ok(
            f"读取 {args.path} 第 {start + 1}-{end} 行（共 {total} 行）",
            stdout=chunk,
            data={
                "sha256": sha256_text(text),
                "total_lines": total,
                "start_line": start + 1,
                "end_line": end,
            },
            truncated=truncated,
        )


class FsWriteArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(description="相对工作区的文件路径")
    content: str = Field(description="文件完整内容")
    expected_sha256: str | None = Field(
        default=None, description="若提供，则要求目标文件当前内容的 sha256 与此一致"
    )


class FsWrite(BaseTool):
    name: ClassVar[str] = "fs_write"
    description: ClassVar[str] = "新建文件（已存在的文件会被拒绝，修改请用 fs_edit）"
    Args = FsWriteArgs
    timeout_s = 15.0
    danger = Danger.WRITE

    async def __call__(self, args: FsWriteArgs, ctx: ToolContext) -> ToolResult:
        try:
            path = resolve_path(ctx.workspace, args.path)
        except PathEscapeError as exc:
            return self.fail(ToolCode.DENIED, str(exc))
        if path.exists():
            return self.fail(
                ToolCode.DENIED,
                f"文件已存在: {args.path}；修改已有文件请用 fs_edit 做精确补丁",
            )
        size = len(args.content.encode("utf-8"))
        if size > MAX_WRITE_BYTES:
            return self.fail(
                ToolCode.INVALID_ARGS, f"内容过大（{size} 字节），上限 {MAX_WRITE_BYTES}"
            )
        _atomic_write_text(path, args.content)
        return self.ok(
            f"新建 {args.path}（{size} 字节）",
            data={"sha256": sha256_text(args.content), "bytes": size},
            artifacts=[args.path],
        )


class EditOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    old: str = Field(min_length=1, description="要被替换的原文片段，必须与文件内容逐字符一致")
    new: str = Field(description="替换后的内容")
    replace_all: bool = Field(default=False, description="为 true 时替换所有匹配")


class FsEditArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(description="相对工作区的文件路径")
    edits: list[EditOp] = Field(min_length=1, description="按顺序应用的补丁列表")
    expected_sha256: str | None = Field(
        default=None, description="文件当前内容的 sha256；不一致说明文件已被改动，拒绝写入"
    )


class FsEdit(BaseTool):
    name: ClassVar[str] = "fs_edit"
    description: ClassVar[str] = (
        "对已有文件做精确补丁：给出 old 片段（必须唯一匹配）与 new 片段。"
        "禁止整文件重写。匹配到 0 处或多处都会失败并回显候选行号。"
    )
    Args = FsEditArgs
    timeout_s = 15.0
    danger = Danger.WRITE

    async def __call__(self, args: FsEditArgs, ctx: ToolContext) -> ToolResult:
        try:
            path = resolve_path(ctx.workspace, args.path)
        except PathEscapeError as exc:
            return self.fail(ToolCode.DENIED, str(exc))
        if not path.exists():
            return self.fail(ToolCode.NOT_FOUND, f"文件不存在: {args.path}")

        original = path.read_text(encoding="utf-8")
        current_sha = sha256_text(original)
        if args.expected_sha256 and args.expected_sha256 != current_sha:
            return self.fail(
                ToolCode.DENIED,
                f"文件已被修改（当前 sha256={current_sha[:12]}），请重新 fs_read 后再编辑",
            )

        text = original
        applied = 0
        for index, edit in enumerate(args.edits):
            count = text.count(edit.old)
            if count == 0:
                return self.fail(
                    ToolCode.NOT_FOUND,
                    f"第 {index + 1} 个补丁的 old 片段在 {args.path} 中未找到；"
                    "请先 fs_read 确认原文（注意缩进与空行）",
                )
            if count > 1 and not edit.replace_all:
                line_numbers = _find_line_numbers(text, edit.old)
                return self.fail(
                    ToolCode.AMBIGUOUS_MATCH,
                    f"第 {index + 1} 个补丁的 old 片段匹配到 {count} 处"
                    f"（行 {line_numbers}），请加长上下文使其唯一，或设 replace_all=true",
                )
            text = text.replace(edit.old, edit.new, -1 if edit.replace_all else 1)
            applied += 1

        if text == original:
            return self.fail(ToolCode.INVALID_ARGS, "补丁没有产生任何变化")

        _atomic_write_text(path, text)
        return self.ok(
            f"修改 {args.path}（{applied} 个补丁，{len(original)} → {len(text)} 字符）",
            data={"sha256": sha256_text(text), "edits": applied},
            artifacts=[args.path],
        )


def _find_line_numbers(text: str, needle: str, limit: int = 5) -> list[int]:
    numbers: list[int] = []
    start = 0
    while len(numbers) < limit:
        found = text.find(needle, start)
        if found < 0:
            break
        numbers.append(text.count("\n", 0, found) + 1)
        start = found + 1
    return numbers


class FsListArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(default=".", description="相对工作区的目录路径")
    depth: int = Field(default=2, ge=1, le=4, description="递归深度")
    include_hidden: bool = Field(default=False, description="是否包含以 . 开头的文件")


class FsList(BaseTool):
    name: ClassVar[str] = "fs_list"
    description: ClassVar[str] = "列出工作区内目录结构（自动跳过 .git/.venv/node_modules 等）"
    Args = FsListArgs
    timeout_s = 10.0
    danger = Danger.SAFE

    async def __call__(self, args: FsListArgs, ctx: ToolContext) -> ToolResult:
        try:
            root = resolve_path(ctx.workspace, args.path)
        except PathEscapeError as exc:
            return self.fail(ToolCode.DENIED, str(exc))
        if not root.exists():
            return self.fail(ToolCode.NOT_FOUND, f"目录不存在: {args.path}")
        if not root.is_dir():
            return self.fail(ToolCode.INVALID_ARGS, f"不是目录: {args.path}")

        entries: list[str] = []
        truncated = False
        base = ctx.workspace.resolve()

        def walk(directory: Path, level: int) -> None:
            nonlocal truncated
            try:
                children = sorted(directory.iterdir(), key=lambda p: (p.is_file(), p.name))
            except OSError:
                return
            for child in children:
                if len(entries) >= MAX_LIST_ENTRIES:
                    truncated = True
                    return
                if child.name in IGNORED_DIRS:
                    continue
                if not args.include_hidden and child.name.startswith("."):
                    continue
                rel = child.relative_to(base).as_posix()
                if child.is_dir():
                    entries.append(f"{rel}/")
                    if level < args.depth:
                        walk(child, level + 1)
                else:
                    entries.append(rel)

        walk(root, 1)
        return self.ok(
            f"列出 {args.path}：{len(entries)} 个条目（深度 {args.depth}）",
            stdout="\n".join(entries),
            data={"count": len(entries)},
            truncated=truncated,
        )


FS_TOOLS: tuple[type[BaseTool], ...] = (FsRead, FsWrite, FsEdit, FsList)
