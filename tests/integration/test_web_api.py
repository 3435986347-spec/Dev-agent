"""Web UI 的 HTTP 层：启动、观察、提问、取消、路径安全。

用 mock provider + dry-run 跑真实状态机，不联网、不花钱。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from devagent.core.state import StateStore
from devagent.core.types import Budget, RunMode
from devagent.web.app import create_app
from devagent.web.manager import RunManager


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(RunManager(runs_dir=tmp_path / "runs")))


def _wait_phase(client: TestClient, run_id: str, phases: set[str], timeout: float = 60) -> dict:
    deadline = time.time() + timeout
    snapshot: dict = {}
    while time.time() < deadline:
        snapshot = client.get(f"/api/runs/{run_id}").json()
        if snapshot.get("phase") in phases:
            return snapshot
        time.sleep(0.2)
    raise AssertionError(f"超时未到 {phases}，当前 {snapshot.get('phase')}")


def test_health(client: TestClient) -> None:
    assert client.get("/api/health").json()["ok"] is True


def test_index_is_served(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "DevAgent" in response.text


def test_static_css(client: TestClient) -> None:
    assert client.get("/static/style.css").status_code == 200


def test_static_rejects_traversal(client: TestClient) -> None:
    response = client.get("/static/../app.py")
    assert response.status_code == 404


def test_unknown_run_is_404(client: TestClient) -> None:
    assert client.get("/api/runs/nope").status_code == 404
    assert client.get("/api/runs/nope/events").json() == []
    assert client.get("/api/runs/nope/files").json() == []


def test_start_dry_run_reaches_done(client: TestClient) -> None:
    """dry-run + mock provider：状态机全流程跑完，不碰网络。"""
    response = client.post(
        "/api/runs",
        json={
            "requirement": "做一个 Python 命令行计算器",
            "provider": "mock",
            "dry_run": True,
            "max_steps": 40,
            "interactive": False,
        },
    )
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]

    snapshot = _wait_phase(client, run_id, {"done", "failed", "blocked"})
    assert snapshot["phase"] == "done", snapshot.get("last_error")

    events = client.get(f"/api/runs/{run_id}/events").json()
    assert events, "应当有事件"
    kinds = {event["kind"] for event in events}
    assert "run_started" in kinds
    assert "phase_entered" in kinds
    # 序号连续，前端才能用 after= 增量拉取
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))

    # 增量拉取：after 之后只返回新事件
    tail = client.get(f"/api/runs/{run_id}/events", params={"after": len(events) - 2}).json()
    assert len(tail) == 2


def test_artifact_and_file_access(client: TestClient) -> None:
    run_id = client.post(
        "/api/runs",
        json={
            "requirement": "写个计算器",
            "provider": "mock",
            "dry_run": True,
            "interactive": False,
        },
    ).json()["run_id"]
    _wait_phase(client, run_id, {"done", "failed", "blocked"})

    artifacts = client.get(f"/api/runs/{run_id}/artifacts").json()
    assert "spec.md" in artifacts
    body = client.get(f"/api/runs/{run_id}/artifacts/spec.md").json()
    assert "计算器" in body["text"] or body["text"]

    files = client.get(f"/api/runs/{run_id}/files").json()
    assert isinstance(files, list)
    assert client.get(f"/api/runs/{run_id}/artifacts/nope.md").status_code == 404


def test_file_path_traversal_blocked(client: TestClient) -> None:
    run_id = client.post(
        "/api/runs",
        json={
            "requirement": "写个计算器",
            "provider": "mock",
            "dry_run": True,
            "interactive": False,
        },
    ).json()["run_id"]
    _wait_phase(client, run_id, {"done", "failed", "blocked"})
    response = client.get(f"/api/runs/{run_id}/file", params={"path": "../../state.json"})
    assert response.status_code == 404


def test_answer_without_pending_question_is_409(client: TestClient) -> None:
    run_id = client.post(
        "/api/runs",
        json={
            "requirement": "写个计算器",
            "provider": "mock",
            "dry_run": True,
            "interactive": False,
        },
    ).json()["run_id"]
    response = client.post(f"/api/runs/{run_id}/answer", json={"answer": "随便"})
    assert response.status_code == 409


def test_cancel_unknown_run(client: TestClient) -> None:
    assert client.post("/api/runs/nope/cancel").json() == {"cancelled": False}


def test_list_runs_reads_from_disk(client: TestClient, tmp_path: Path) -> None:
    """命令行启动的 run 也要能在 UI 里看到——这是"只读文件"设计的好处。"""
    store = StateStore(tmp_path / "runs", "cli-run")
    store.create("命令行启动的任务", mode=RunMode.REAL, budget=Budget())
    rows = client.get("/api/runs").json()
    assert any(row["run_id"] == "cli-run" for row in rows)
    row = next(row for row in rows if row["run_id"] == "cli-run")
    assert row["live"] is False


def test_stream_ends_with_done_event(client: TestClient) -> None:
    run_id = client.post(
        "/api/runs",
        json={
            "requirement": "写个计算器",
            "provider": "mock",
            "dry_run": True,
            "interactive": False,
        },
    ).json()["run_id"]
    _wait_phase(client, run_id, {"done", "failed", "blocked"})

    with client.stream("GET", f"/api/runs/{run_id}/stream") as response:
        assert response.status_code == 200
        chunks = []
        for line in response.iter_lines():
            if line:
                chunks.append(line)
            if any("event: done" in item for item in chunks):
                break
    text = "\n".join(chunks)
    assert "data:" in text
    assert "event: done" in text


def test_snapshot_contains_plan_and_budget(client: TestClient) -> None:
    run_id = client.post(
        "/api/runs",
        json={
            "requirement": "写个计算器",
            "provider": "mock",
            "dry_run": True,
            "interactive": False,
        },
    ).json()["run_id"]
    snapshot = _wait_phase(client, run_id, {"done", "failed", "blocked"})
    assert snapshot["phase_order"][0] == "clarify"
    assert snapshot["plan"], "应当有计划"
    assert "budget" in snapshot and "usage" in snapshot
    assert json.dumps(snapshot)  # 可序列化


def test_question_timeout_does_not_hang(tmp_path: Path) -> None:
    """界面上不回答时，run 不能永久挂住——超时后按默认方案继续。

    实测过没有超时的后果：关掉浏览器，run 就卡在 clarify 不动了。
    """
    manager = RunManager(runs_dir=tmp_path / "runs", question_timeout_s=0.5)
    client = TestClient(create_app(manager))

    run_id = client.post(
        "/api/runs",
        json={
            "requirement": "做个记账小工具",
            "provider": "mock",
            "dry_run": True,
            "max_steps": 40,
            "interactive": True,
        },
    ).json()["run_id"]

    snapshot = _wait_phase(client, run_id, {"done", "failed", "blocked"}, timeout=90)
    assert snapshot["phase"] in {"done", "failed", "blocked"}
    events = client.get(f"/api/runs/{run_id}/events").json()
    answers = [e for e in events if e["kind"] == "human_answer"]
    if answers:
        assert any("未回答" in json.dumps(e, ensure_ascii=False) for e in answers)


def test_cancel_leaves_terminal_state(client: TestClient) -> None:
    """取消后状态必须是终态，不能停在中间——否则界面会永远显示"运行中"。"""
    run_id = client.post(
        "/api/runs",
        json={
            "requirement": "写个计算器",
            "provider": "mock",
            "dry_run": True,
            "interactive": False,
        },
    ).json()["run_id"]
    client.post(f"/api/runs/{run_id}/cancel")

    deadline = time.time() + 30
    phase = None
    while time.time() < deadline:
        phase = client.get(f"/api/runs/{run_id}").json()["phase"]
        if phase in {"done", "failed", "blocked"}:
            break
        time.sleep(0.2)
    assert phase in {"done", "failed", "blocked"}, f"取消后仍停在 {phase}"
