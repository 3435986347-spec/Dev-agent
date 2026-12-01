"""精确补丁（unified diff）：给模型第二条编辑路径。

为什么除了 `fs_edit` 还要这个：
- 有些模型更擅长输出 diff 而不是"old/new 片段"；
- 当改动跨多行、带上下文时，diff 的表达更紧凑。

实现要点：**先在内存里把全部 hunk 验证并应用完，再落盘**。
任何一个 hunk 的上下文对不上就整体失败，绝不写半截文件。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from devagent.core.types import Danger, ToolCode, ToolResult
from devagent.sandbox.pathguard import resolve_in_workspace
from devagent.tools.base import BaseTool, ToolContext

_HUNK_HEADER = re.compile(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@")
_FILE_HEADER = re.compile(r"^\+\+\+\s+(?:b/)?(.+?)\s*$")
_DEV_NULL = "/dev/null"


@dataclass
class Hunk:
    old_start: int
    lines: list[tuple[str, str]] = field(default_factory=list)
    no_newline_at_end: bool = False

    @property
    def before(self) -> list[str]:
        return [text for kind, text in self.lines if kind in {" ", "-"}]

    @property
    def after(self) -> list[str]:
        return [text for kind, text in self.lines if kind in {" ", "+"}]


@dataclass
class FilePatch:
    path: str
    hunks: list[Hunk] = field(default_factory=list)
    is_new: bool = False


class PatchParseError(ValueError):
    pass


def parse_patch(text: str) -> list[FilePatch]:
    """解析 unified diff。只支持标准格式，不猜。"""
    patches: list[FilePatch] = []
    current: FilePatch | None = None
    hunk: Hunk | None = None

    for raw in text.splitlines():
        if raw.startswith("--- "):
            old = raw[4:].strip()
            current = FilePatch(path="", is_new=old.startswith(_DEV_NULL) or old == _DEV_NULL)
            continue
        if raw.startswith("+++ "):
            match = _FILE_HEADER.match(raw)
            if not match or current is None:
                raise PatchParseError(f"无法解析文件头: {raw}")
            current.path = match.group(1)
            patches.append(current)
            continue
        if raw.startswith("@@"):
            match = _HUNK_HEADER.match(raw)
            if not match or current is None:
                raise PatchParseError(f"无法解析 hunk 头: {raw}")
            hunk = Hunk(old_start=int(match.group(1)))
            current.hunks.append(hunk)
            continue
        if hunk is not None:
            if raw.startswith("\\"):  # "\ No newline at end of file"
                hunk.no_newline_at_end = True
                continue
            prefix, body = (raw[:1], raw[1:]) if raw else (" ", "")
            if prefix not in {" ", "-", "+"}:
                if raw.strip() == "":
                    hunk.lines.append((" ", ""))
                    continue
                raise PatchParseError(f"无法解析补丁行: {raw}")
            hunk.lines.append((prefix, body))

    if not patches:
        raise PatchParseError("补丁为空或格式不对")
    for patch in patches:
        if not patch.path:
            raise PatchParseError("补丁缺少 +++ 文件路径")
        if not patch.hunks:
            raise PatchParseError(f"{patch.path} 没有 hunk")
    return patches


def apply_hunks(original: str, patch: FilePatch) -> str:
    """把 hunk 应用到文本。返回新文本；对不上就抛 PatchParseError。"""
    # 新文件（original 为空）默认以换行结尾，除非补丁显式声明没有
    declared_no_newline = any(h.no_newline_at_end for h in patch.hunks)
    had_trailing_newline = (original.endswith("\n") or not original) and not declared_no_newline
    lines = original.splitlines()
    offset = 0

    for hunk in patch.hunks:
        before = hunk.before
        after = hunk.after
        expected = max(0, hunk.old_start - 1 + offset)
        index = _locate(lines, before, expected)
        if index < 0:
            raise PatchParseError(
                f"{patch.path}: 第 {hunk.old_start} 行附近的上下文对不上，"
                "请先 fs_read 确认文件当前内容"
            )
        lines[index : index + len(before)] = after
        offset += len(after) - len(before)

    result = "\n".join(lines)
    return result + "\n" if had_trailing_newline and not result.endswith("\n") else result


def _locate(lines: list[str], block: list[str], expected: int, window: int = 200) -> int:
    if not block:
        return min(expected, len(lines))
    lower = max(0, expected - window)
    upper = min(len(lines) - len(block), expected + window)
    # 先试精确位置，再向两侧扩，优先靠近 expected 的
    for delta in range(0, window + 1):
        for candidate in (expected - delta, expected + delta):
            if lower <= candidate <= upper and lines[candidate : candidate + len(block)] == block:
                return candidate
    return -1


class ApplyDiffArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patch_text: str = Field(description="标准 unified diff（含 --- / +++ / @@ 头）")


class ApplyDiff(BaseTool):
    name: ClassVar[str] = "fs_apply_diff"
    description: ClassVar[str] = (
        "用 unified diff 精确修改文件。全部 hunk 校验通过才落盘，任一处上下文不匹配则整体失败"
    )
    Args = ApplyDiffArgs
    timeout_s = 30.0
    danger = Danger.WRITE

    async def __call__(self, args: ApplyDiffArgs, ctx: ToolContext) -> ToolResult:
        try:
            patches = parse_patch(args.patch_text)
        except PatchParseError as exc:
            return self.fail(ToolCode.INVALID_ARGS, str(exc))

        staged: list[tuple[Path, str, str]] = []  # (target, old, new)
        for patch in patches:
            try:
                target = resolve_in_workspace(ctx.workspace, patch.path)
            except Exception as exc:  # noqa: BLE001
                return self.fail(ToolCode.DENIED, str(exc))

            if patch.is_new:
                if target.exists():
                    return self.fail(ToolCode.DENIED, f"新建文件已存在: {patch.path}")
                original = ""
            else:
                if not target.is_file():
                    return self.fail(ToolCode.NOT_FOUND, f"文件不存在: {patch.path}")
                original = target.read_text(encoding="utf-8")

            try:
                updated = apply_hunks(original, patch)
            except PatchParseError as exc:
                return self.fail(ToolCode.AMBIGUOUS_MATCH, str(exc))
            staged.append((target, original, updated))

        # 全部通过校验后才落盘
        for target, _old, updated in staged:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".devagent.tmp")
            tmp.write_text(updated, encoding="utf-8")
            os.replace(tmp, target)

        files = [str(item[0].relative_to(ctx.workspace.resolve())) for item in staged]
        hunks = sum(len(patch.hunks) for patch in patches)
        return ToolResult(
            ok=True,
            code=ToolCode.OK,
            summary=f"应用补丁：{len(files)} 个文件，{hunks} 个 hunk",
            artifacts=files,
            data={"files": files, "hunks": hunks},
        )
