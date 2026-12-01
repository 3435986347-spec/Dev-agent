from __future__ import annotations

import json
from pathlib import Path

import pytest

from devagent.core.state import StateStore, list_runs, workspace_fingerprint
from devagent.core.types import Budget, RunMode, RunState
from devagent.errors import StateError


def test_create_and_load_roundtrip(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "runs", "run-1")
    created = store.create("做一个计算器", mode=RunMode.DRY_RUN, budget=Budget(max_steps=7))
    loaded = store.load()
    assert loaded.run_id == created.run_id
    assert loaded.requirement == "做一个计算器"
    assert loaded.mode is RunMode.DRY_RUN
    assert loaded.budget.max_steps == 7
    assert store.workspace.is_dir()


def test_create_twice_fails(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "runs", "run-1")
    store.create("x")
    with pytest.raises(StateError, match="已存在"):
        store.create("y")


def test_save_is_atomic_and_leaves_no_tmp(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "runs", "run-1")
    state = store.create("x")
    state.step = 42
    store.save(state)
    assert json.loads(store.state_path.read_text(encoding="utf-8"))["step"] == 42
    assert not list(store.run_dir.glob("*.tmp"))


def test_corrupted_state_raises_state_error(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "runs", "run-1")
    store.create("x")
    store.state_path.write_text("{ 坏掉的", encoding="utf-8")
    with pytest.raises(StateError, match="损坏"):
        store.load()


def test_fingerprint_changes_when_workspace_changes(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    before = workspace_fingerprint(ws)
    (ws / "a.py").write_text("x = 1", encoding="utf-8")
    after = workspace_fingerprint(ws)
    assert before != after


def test_fingerprint_ignores_build_artifacts(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "a.py").write_text("x = 1", encoding="utf-8")
    before = workspace_fingerprint(ws)
    (ws / ".venv").mkdir()
    (ws / ".venv" / "lib.py").write_text("noise", encoding="utf-8")
    (ws / "__pycache__").mkdir()
    (ws / "__pycache__" / "a.pyc").write_text("noise", encoding="utf-8")
    assert workspace_fingerprint(ws) == before


def test_checkpoint_records_fingerprint(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "runs", "run-1")
    state = store.create("x")
    (store.workspace / "new.py").write_text("y = 2", encoding="utf-8")
    store.checkpoint(state)
    payload = json.loads(store.checkpoint_path.read_text(encoding="utf-8"))
    assert payload["workspace_fingerprint"] == state.workspace_fingerprint
    assert payload["run_id"] == "run-1"


def test_artifacts_and_snapshot(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "runs", "run-1")
    store.create("x")
    store.write_artifact("spec.md", "# 规格\n")
    assert store.artifact_exists("spec.md")
    assert store.read_artifact("spec.md") == "# 规格\n"

    (store.workspace / "keep.py").write_text("x", encoding="utf-8")
    (store.workspace / ".venv").mkdir()
    (store.workspace / ".venv" / "skip.py").write_text("x", encoding="utf-8")
    dest = store.snapshot_workspace(tmp_path / "clean")
    assert (dest / "keep.py").exists()
    assert not (dest / ".venv").exists()


def test_list_runs_sorted_desc(tmp_path: Path) -> None:
    root = tmp_path / "runs"
    for run_id in ("a", "b"):
        StateStore(root, run_id).create("x")
    assert list_runs(root) == ["b", "a"]


def test_terminal_flag() -> None:
    from devagent.core.types import Phase

    state = RunState(run_id="r", requirement="x")
    assert not state.is_terminal
    state.phase = Phase.DONE
    assert state.is_terminal
