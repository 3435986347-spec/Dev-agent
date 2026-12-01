"""运行状态的持久化。

目录约定（每个 run 一个目录，自带完整证据）：
    runs/<run_id>/
        state.json        # 原子写：tmp -> os.replace，避免半截文件
        checkpoint.json   # 阶段边界的轻量快照
        events.jsonl      # 事件流（由 EventStore 维护）
        workspace/        # 被开发的项目
        artifacts/        # spec/design/plan/review/report
        prompts/          # 每次 LLM 调用的请求与响应（脱敏）
        logs/
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from devagent.core.types import Budget, RunMode, RunState, utcnow
from devagent.errors import StateError

IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        "dist",
        "build",
        "target",
        ".next",
        ".idea",
        ".vscode",
    }
)


def _iter_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in root.rglob("*"):
        if any(part in IGNORED_DIRS for part in path.relative_to(root).parts):
            continue
        if path.is_file() and not path.is_symlink():
            files.append(path)
    return sorted(files)


def workspace_fingerprint(root: Path) -> str:
    """工作区指纹：文件集合 + 大小 + mtime。

    不读内容（大仓库太慢），只用来判断"工作区是否被外部改动过"。
    """
    if not root.exists():
        return "empty"
    digest = hashlib.sha256()
    for path in _iter_files(root):
        stat = path.stat()
        rel = path.relative_to(root).as_posix()
        digest.update(f"{rel}:{stat.st_size}:{stat.st_mtime_ns}\n".encode())
    return digest.hexdigest()[:16]


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    with tmp.open("rb") as fh:
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    try:
        dir_fd = os.open(path.parent, os.O_DIRECTORY)
    except (AttributeError, OSError):  # Windows 没有 O_DIRECTORY
        return
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


class StateStore:
    def __init__(self, runs_root: Path, run_id: str) -> None:
        self.runs_root = runs_root
        self.run_id = run_id
        self.run_dir = runs_root / run_id
        self.workspace = self.run_dir / "workspace"
        self.artifacts = self.run_dir / "artifacts"
        self.prompts_dir = self.run_dir / "prompts"
        self.logs_dir = self.run_dir / "logs"
        self.state_path = self.run_dir / "state.json"
        self.checkpoint_path = self.run_dir / "checkpoint.json"

    # ------------------------------------------------------------------ #
    def ensure_dirs(self) -> None:
        for path in (self.workspace, self.artifacts, self.prompts_dir, self.logs_dir):
            path.mkdir(parents=True, exist_ok=True)

    def create(
        self,
        requirement: str,
        *,
        mode: RunMode = RunMode.REAL,
        budget: Budget | None = None,
    ) -> RunState:
        if self.state_path.exists():
            raise StateError(f"run 已存在: {self.run_id}")
        self.ensure_dirs()
        state = RunState(
            run_id=self.run_id,
            requirement=requirement,
            mode=mode,
            budget=budget or Budget(),
        )
        state.workspace_fingerprint = workspace_fingerprint(self.workspace)
        self.save(state)
        return state

    def load(self) -> RunState:
        if not self.state_path.exists():
            raise StateError(f"找不到 state.json: {self.state_path}")
        try:
            raw = self.state_path.read_text(encoding="utf-8")
            return RunState.model_validate_json(raw)
        except Exception as exc:
            raise StateError(f"state.json 损坏: {exc}") from exc

    def save(self, state: RunState) -> None:
        state.updated_at = utcnow()
        _atomic_write(self.state_path, state.model_dump_json(indent=2))

    def checkpoint(self, state: RunState) -> None:
        state.workspace_fingerprint = workspace_fingerprint(self.workspace)
        payload = {
            "run_id": state.run_id,
            "phase": state.phase.value,
            "step": state.step,
            "usage": state.usage.model_dump(),
            "failure_streak": state.failure_streak,
            "fix_round": state.fix_round,
            "workspace_fingerprint": state.workspace_fingerprint,
            "ts": utcnow().isoformat(),
        }
        _atomic_write(self.checkpoint_path, json.dumps(payload, ensure_ascii=False, indent=2))

    # ------------------------------------------------------------------ #
    def artifact(self, name: str) -> Path:
        return self.artifacts / name

    def write_artifact(self, name: str, text: str) -> Path:
        path = self.artifact(name)
        _atomic_write(path, text)
        return path

    def read_artifact(self, name: str) -> str | None:
        path = self.artifact(name)
        return path.read_text(encoding="utf-8") if path.exists() else None

    def artifact_exists(self, name: str) -> bool:
        return self.artifact(name).exists()

    def snapshot_workspace(self, dest: Path) -> Path:
        """复制工作区（不含依赖与构建产物），用于干净环境 DoD 校验。"""
        if dest.exists():
            shutil.rmtree(dest)

        def ignore(_dir: str, names: list[str]) -> set[str]:
            return {n for n in names if n in IGNORED_DIRS}

        shutil.copytree(self.workspace, dest, ignore=ignore)
        return dest


def list_runs(runs_root: Path) -> list[str]:
    if not runs_root.exists():
        return []
    runs = [
        p.name
        for p in runs_root.iterdir()
        if p.is_dir() and (p / "state.json").exists()
    ]
    return sorted(runs, reverse=True)
