"""共享测试夹具。

约定：单元测试不允许联网、不允许依赖 Docker、不允许碰真实用户目录。
凡是需要外部环境的用例，一律打 `integration` 标记并在 M2 之后写。
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from devagent.tools.base import ToolContext


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    return ws


@pytest.fixture
def tool_ctx(workspace: Path) -> ToolContext:
    return ToolContext(run_id="test-run", workspace=workspace, dry_run=True)


@pytest.fixture
def prompts_dir() -> Iterator[Path]:
    root = Path(__file__).resolve().parents[1] / "prompts"
    assert root.exists(), f"提示词目录不存在: {root}"
    yield root
