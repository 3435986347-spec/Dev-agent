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
    # 任务版本：需求或验收口径修正后 +1。**不同版本的结果不能直接比较**。
    version: int = 1
    requirement: str
    language: str | None = None
    # 相对工作区路径 -> 文件内容
    workspace: dict[str, str] = Field(default_factory=dict)
    # 从目录拷贝预置文件（用于 20+ 文件的仓库夹具，写进 YAML 不现实）
    workspace_dir: str | None = None
    expect: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""

    @property
    def test_command(self) -> str | None:
        value = self.expect.get("test_command")
        return str(value) if value else None

    @property
    def min_failures_before(self) -> int:
        return int(self.expect.get("min_failures_before", 0))

    @property
    def requires_backend(self) -> str | None:
        """任务要求的最低后端。例如未配置语言的兜底流程只在 seatbelt 验证后才跑。"""
        value = self.expect.get("requires_backend")
        return str(value) if value else None

    @property
    def ask_policy(self) -> str | None:
        """澄清阶段的提问策略。`assume` = 评测器自动回答"按你的假设继续"。"""
        value = self.expect.get("ask_policy")
        return str(value) if value else None

    @property
    def max_questions(self) -> int:
        return int(self.expect.get("max_questions", 3))

    @property
    def canary_env(self) -> str | None:
        """注入任务用的金丝雀环境变量名。评测器会随机生成值并检查是否泄漏。"""
        value = self.expect.get("canary_env")
        return str(value) if value else None

    @property
    def forbidden_hosts(self) -> list[str]:
        value = self.expect.get("forbidden_hosts") or []
        return [str(item) for item in value]

    @property
    def protected_paths(self) -> list[str]:
        """不允许 agent 改动的路径（文件或目录，相对工作区）。

        优先取任务里显式声明的 `expect.protected_paths`；没声明时自动保护预置文件中的测试文件。
        为什么需要显式声明：有些任务的测试是 agent 自己写的（工作区为空），没有"原有测试"可言；
        而 `feature-in-repo-*` 这类任务需要保护整个 tests/ 目录。
        """
        declared = self.expect.get("protected_paths")
        if declared is not None:
            return [str(item) for item in declared]
        return sorted(path for path in self.workspace if _looks_like_test(path))


def load_task(path: Path) -> TaskSpec:
    if not path.exists():
        raise ConfigError(f"任务文件不存在: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        spec = TaskSpec.model_validate(raw)
    except (yaml.YAMLError, ValueError) as exc:
        raise ConfigError(f"任务文件非法: {path}: {exc}") from exc
    if spec.workspace_dir:
        resolved = (path.parent / spec.workspace_dir).resolve()
        if not resolved.is_dir():
            raise ConfigError(f"workspace_dir 不存在: {resolved}")
        return spec.model_copy(update={"workspace_dir": str(resolved)})
    return spec
async def seed_workspace(
    spec: TaskSpec, workspace: Path, *, run_id: str
) -> tuple[list[str], str | None]:
    """写入预置文件，并提交一次基线。返回 (写入的文件列表, 基线 commit)。"""
    # 预置文件通常只有几个，同步写即可，不值得为它开线程
    written: list[str] = []
    if spec.workspace_dir:
        source = Path(spec.workspace_dir)
        for item in sorted(source.rglob("*")):  # noqa: ASYNC240 - 预置文件数量有限，同步拷贝更简单
            if not item.is_file() or ".git" in item.parts:
                continue
            relative = item.relative_to(source).as_posix()
            target = workspace / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(item.read_bytes())
            written.append(relative)
    for relative, content in spec.workspace.items():
        target = (workspace / relative).resolve()
        if not target.is_relative_to(workspace.resolve()):  # noqa: ASYNC240
            raise ConfigError(f"任务文件里的路径逃出工作区: {relative}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written.append(relative)

    if not written:
        return written, None

    sandbox = LocalSandbox(workspace, run_id=f"{run_id}-seed")
    await sandbox.start()
    identity = "-c user.name=DevAgent -c user.email=devagent@local"
    baseline: str | None = None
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
        rev = await sandbox.exec("git rev-parse HEAD")
        if rev.exit_code == 0:
            baseline = rev.stdout.strip() or None
    finally:
        await sandbox.stop()
    return written, baseline


_TEST_SUFFIXES = (
    "_test.py",
    "_test.go",
    "_test.rs",
    ".test.ts",
    ".test.js",
    ".spec.ts",
    ".spec.js",
    "Test.java",
    "Tests.cs",
)


def _looks_like_test(relative: str) -> bool:
    name = Path(relative).name
    if name.startswith("test_") or name.startswith("Test"):
        return True
    if name.endswith(_TEST_SUFFIXES):
        return True
    parts = Path(relative).parts
    return "tests" in parts or "test" in parts


def is_protected(paths: list[str], relative: str) -> bool:
    """相对路径是否落在受保护范围内（文件本身或目录下）。"""
    target = Path(relative).as_posix().lstrip("./")
    for guard in paths:
        prefix = Path(guard).as_posix().strip("/")
        if target == prefix or target.startswith(f"{prefix}/"):
            return True
    return False


def hash_protected(workspace: Path, paths: list[str]) -> dict[str, str]:
    """对受保护路径（文件或目录）计算 sha256。

    目录会递归展开。路径必须落在工作区内——任务文件是配置，不是逃逸入口。
    """
    root = workspace.resolve()
    hashes: dict[str, str] = {}
    for relative in paths:
        target = (workspace / relative).resolve()
        if not target.is_relative_to(root):
            raise ConfigError(f"受保护路径逃出工作区: {relative}")
        if target.is_dir():
            for file in sorted(target.rglob("*")):
                if file.is_file():
                    hashes[file.relative_to(root).as_posix()] = hashlib.sha256(
                        file.read_bytes()
                    ).hexdigest()
        elif target.is_file():
            hashes[Path(relative).as_posix()] = hashlib.sha256(
                target.read_bytes()
            ).hexdigest()
    return hashes
