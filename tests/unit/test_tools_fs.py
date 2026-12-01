from __future__ import annotations

from pathlib import Path

import pytest

from devagent.core.types import ToolCode
from devagent.errors import PathEscapeError
from devagent.tools.base import ToolContext
from devagent.tools.dryrun import DRYRUN_TOOLS
from devagent.tools.fs import FsEdit, FsList, FsRead, FsWrite, resolve_path
from devagent.tools.registry import ToolRegistry


@pytest.fixture
def registry() -> ToolRegistry:
    return ToolRegistry([FsRead, FsWrite, FsEdit, FsList, *DRYRUN_TOOLS])


async def test_write_then_read_roundtrip(
    registry: ToolRegistry, tool_ctx: ToolContext
) -> None:
    write = await registry.call(
        "fs_write", {"path": "a.py", "content": "x = 1\ny = 2\n"}, tool_ctx
    )
    assert write.ok and write.code is ToolCode.OK
    assert write.data["bytes"] == 12

    read = await registry.call("fs_read", {"path": "a.py"}, tool_ctx)
    assert read.ok
    assert read.stdout == "x = 1\ny = 2"
    assert read.data["total_lines"] == 2
    assert read.data["sha256"] == write.data["sha256"]


async def test_write_refuses_existing_file(
    registry: ToolRegistry, tool_ctx: ToolContext
) -> None:
    await registry.call("fs_write", {"path": "a.py", "content": "x"}, tool_ctx)
    second = await registry.call("fs_write", {"path": "a.py", "content": "y"}, tool_ctx)
    assert not second.ok
    assert second.code is ToolCode.DENIED
    assert "fs_edit" in second.summary


async def test_edit_applies_precise_patch(
    registry: ToolRegistry, tool_ctx: ToolContext
) -> None:
    await registry.call("fs_write", {"path": "a.py", "content": "x = 1\ny = 2\n"}, tool_ctx)
    result = await registry.call(
        "fs_edit",
        {"path": "a.py", "edits": [{"old": "x = 1", "new": "x = 10"}]},
        tool_ctx,
    )
    assert result.ok
    read = await registry.call("fs_read", {"path": "a.py"}, tool_ctx)
    assert read.stdout == "x = 10\ny = 2"


async def test_edit_reports_ambiguous_match(
    registry: ToolRegistry, tool_ctx: ToolContext
) -> None:
    await registry.call(
        "fs_write", {"path": "a.py", "content": "v = 1\nv = 1\n"}, tool_ctx
    )
    result = await registry.call(
        "fs_edit", {"path": "a.py", "edits": [{"old": "v = 1", "new": "v = 2"}]}, tool_ctx
    )
    assert not result.ok
    assert result.code is ToolCode.AMBIGUOUS_MATCH
    assert "行 [1, 2]" in result.summary


async def test_edit_replace_all(
    registry: ToolRegistry, tool_ctx: ToolContext
) -> None:
    await registry.call("fs_write", {"path": "a.py", "content": "v = 1\nv = 1\n"}, tool_ctx)
    result = await registry.call(
        "fs_edit",
        {"path": "a.py", "edits": [{"old": "v = 1", "new": "v = 2", "replace_all": True}]},
        tool_ctx,
    )
    assert result.ok
    read = await registry.call("fs_read", {"path": "a.py"}, tool_ctx)
    assert read.stdout == "v = 2\nv = 2"


async def test_edit_missing_snippet_does_not_touch_file(
    registry: ToolRegistry, tool_ctx: ToolContext
) -> None:
    await registry.call("fs_write", {"path": "a.py", "content": "x = 1\n"}, tool_ctx)
    before = (tool_ctx.workspace / "a.py").read_text(encoding="utf-8")
    result = await registry.call(
        "fs_edit", {"path": "a.py", "edits": [{"old": "z = 9", "new": "z = 10"}]}, tool_ctx
    )
    assert result.code is ToolCode.NOT_FOUND
    assert (tool_ctx.workspace / "a.py").read_text(encoding="utf-8") == before


async def test_edit_rejects_stale_sha(
    registry: ToolRegistry, tool_ctx: ToolContext
) -> None:
    await registry.call("fs_write", {"path": "a.py", "content": "x = 1\n"}, tool_ctx)
    result = await registry.call(
        "fs_edit",
        {
            "path": "a.py",
            "edits": [{"old": "x = 1", "new": "x = 2"}],
            "expected_sha256": "0" * 64,
        },
        tool_ctx,
    )
    assert result.code is ToolCode.DENIED
    assert "已被修改" in result.summary


@pytest.mark.parametrize("path", ["../escape.py", "/etc/passwd", "a/../../b.py", ""])
def test_path_escape_is_rejected(path: str, tool_ctx: ToolContext) -> None:
    with pytest.raises(PathEscapeError):
        resolve_path(tool_ctx.workspace, path)


async def test_escape_returns_denied_not_exception(
    registry: ToolRegistry, tool_ctx: ToolContext
) -> None:
    result = await registry.call("fs_write", {"path": "../x.py", "content": "x"}, tool_ctx)
    assert result.code is ToolCode.DENIED
    assert not (tool_ctx.workspace.parent / "x.py").exists()


async def test_symlink_escape_is_rejected(
    registry: ToolRegistry, tool_ctx: ToolContext, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (tool_ctx.workspace / "link").symlink_to(outside, target_is_directory=True)
    result = await registry.call(
        "fs_write", {"path": "link/evil.py", "content": "x"}, tool_ctx
    )
    assert result.code is ToolCode.DENIED
    assert not (outside / "evil.py").exists()


async def test_list_skips_ignored_dirs(
    registry: ToolRegistry, tool_ctx: ToolContext
) -> None:
    await registry.call("fs_write", {"path": "src/a.py", "content": "x"}, tool_ctx)
    await registry.call("fs_write", {"path": ".venv/lib.py", "content": "x"}, tool_ctx)
    result = await registry.call("fs_list", {"path": "."}, tool_ctx)
    assert result.ok
    assert "src/a.py" in result.stdout
    assert ".venv" not in result.stdout


async def test_unknown_tool_and_bad_args(
    registry: ToolRegistry, tool_ctx: ToolContext
) -> None:
    unknown = await registry.call("nope", {}, tool_ctx)
    assert unknown.code is ToolCode.NOT_FOUND
    bad = await registry.call("fs_read", {"bogus": 1}, tool_ctx)
    assert bad.code is ToolCode.INVALID_ARGS
    assert "path" in bad.summary


async def test_simulated_tools_are_marked(
    registry: ToolRegistry, tool_ctx: ToolContext
) -> None:
    result = await registry.call("test_run", {"suite": "test"}, tool_ctx)
    assert result.ok
    assert result.simulated is True
    assert "模拟" in result.summary


async def test_schemas_expose_args(registry: ToolRegistry) -> None:
    schemas = {s.name: s for s in registry.schemas()}
    assert "fs_edit" in schemas
    props = schemas["fs_edit"].parameters["properties"]
    assert "edits" in props
    assert schemas["fs_edit"].parameters["required"] == ["path", "edits"]
