"""任务文件：把"要做什么"从命令行字符串变成可版本化的 YAML。

一个任务文件 = 需求 + 预置工作区（含失败测试）+ 期望。
这样"修复类任务"才能被复现：同样的初始状态、同样的失败、同样的判定标准。

预置工作区会在开始前**提交一次基线**，否则 `git diff -- tests/` 无法证明
"测试没被改动"——改动会和初始状态混在同一个提交里。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from devagent.errors import ConfigError
from devagent.sandbox.local import LocalSandbox


class TaskSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    requirement: str
    language: str | None = None
    # 相对工作区路径 -> 文件内容
    workspace: dict[str, str] = Field(default_factory=dict)
    expect: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""

    @property
    def test_command(self) -> str | None:
        value = self.expect.get("test_command")
        return str(value) if value else None

    @property
    def min_failures_before(self) -> int:
        return int(self.expect.get("min_failures_before", 0))


def load_task(path: Path) -> TaskSpec:
    if not path.exists():
        raise ConfigError(f"任务文件不存在: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return TaskSpec.model_validate(raw)
    except (yaml.YAMLError, ValueError) as exc:
        raise ConfigError(f"任务文件非法: {path}: {exc}") from exc


async def seed_workspace(
    spec: TaskSpec, workspace: Path, *, run_id: str
) -> list[str]:
    """写入预置文件，并提交一次基线。返回写入的文件列表。"""
    # 预置文件通常只有几个，同步写即可，不值得为它开线程
    written: list[str] = []
    for relative, content in spec.workspace.items():
        target = (workspace / relative).resolve()
        if not target.is_relative_to(workspace.resolve()):  # noqa: ASYNC240
            raise ConfigError(f"任务文件里的路径逃出工作区: {relative}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written.append(relative)

    if not written:
        return written

    sandbox = LocalSandbox(workspace, run_id=f"{run_id}-seed")
    await sandbox.start()
    identity = "-c user.name=DevAgent -c user.email=devagent@local"
    try:
        for command in (
            "git init -q",
            f"git {identity} add -A",
            f"git {identity} commit -q -m 'chore: 初始状态（含失败测试）'",
        ):
            result = await sandbox.exec(command)
            if result.exit_code != 0:
                # 基线提交失败会让后续"测试是否被改动"的检查失去意义，必须立刻报错
                raise ConfigError(
                    f"预置工作区失败（{command}）: "
                    f"{(result.stderr or result.stdout)[:300]}"
                )
    finally:
        await sandbox.stop()
    return written


def test_file_hashes(workspace: Path) -> dict[str, str]:
    """记录预置测试文件的哈希，用于交付前校验"测试有没有被改过"。"""
    hashes: dict[str, str] = {}
    for path in sorted(workspace.rglob("tests/**/*.py")) + sorted(
        workspace.glob("test_*.py")
    ):
        if path.is_file():
            hashes[path.relative_to(workspace).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return hashes
