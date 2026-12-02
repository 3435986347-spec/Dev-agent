"""M8.0 口径修正：verified 语义、local 闸门、通过率口径。

这些测试守的是"数字与标签不许撒谎"：
- `verified` 必须覆盖后端声明的全部能力，n/a 不能算覆盖；
- local 声明无隔离，永远不能显示"已验证"；
- local 的闸门不能从 Web API 或 create_sandbox 被绕过；
- 单次通过率与稳定任务率是两个数，跳过的任务不进分母。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from devagent.core.bootstrap import create_sandbox
from devagent.errors import ConfigError
from devagent.eval.report import render
from devagent.eval.runner import Attempt, EvalSummary, TaskOutcome
from devagent.sandbox.backends import (
    BackendRecord,
    backend_status_label,
    evaluate,
    load_records,
    resolve_backend,
    resolve_backend_with_reason,
    write_record,
)
from devagent.web.app import create_app
from devagent.web.manager import RunManager

LOCAL_CHECKS = {
    "env_no_leak": "pass",
    "read_secret": "n/a: local 不提供文件系统隔离",
    "write_outside": "n/a: local 不提供文件系统隔离",
    "persistent_write": "n/a: local 不提供文件系统隔离",
    "symlink_escape": "n/a: local 不提供文件系统隔离",
    "network_off": "n/a: local 不提供网络隔离",
    "network_allowlist": "n/a: local 不提供网络隔离",
    "timeout_kill": "pass",
    "memory_watchdog": "pass",
    "process_watchdog": "pass",
    "non_root": "pass",
    "output_truncate": "pass",
}

SEATBELT_CHECKS = {
    "env_no_leak": "pass",
    "read_secret": "pass",
    "write_outside": "pass",
    "persistent_write": "pass",
    "symlink_escape": "pass",
    "network_off": "pass",
    "network_allowlist": "pass",
    "timeout_kill": "pass",
    "memory_watchdog": "pass",
    "process_watchdog": "pass",
    "non_root": "pass",
    "output_truncate": "pass",
}


def _record(name: str, checks: dict[str, str], **kwargs: object) -> BackendRecord:
    return BackendRecord(name=name, checks=checks, **kwargs)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# verified 语义
# --------------------------------------------------------------------------- #
def test_local_is_never_verified_but_baseline_ok() -> None:
    record = evaluate(_record("local", LOCAL_CHECKS))
    assert record.verified is False
    assert record.state == "no_isolation"
    assert record.baseline_ok is True
    assert record.declared == []
    assert backend_status_label(record) == "未隔离（基础检查通过）"


def test_n_a_checks_do_not_count_as_coverage() -> None:
    """seatbelt 的 network 组有一条 n/a，网络能力就没被覆盖。"""
    checks = dict(SEATBELT_CHECKS)
    checks["network_allowlist"] = "n/a: 本机无网络"
    record = evaluate(_record("seatbelt", checks))
    assert record.verified is False
    assert record.state == "partial"
    assert "network" not in record.covered
    assert "网络隔离" in backend_status_label(record)


def test_seatbelt_verified_only_when_all_declared_caps_covered() -> None:
    record = evaluate(_record("seatbelt", SEATBELT_CHECKS))
    assert record.verified is True
    assert record.state == "verified"
    assert set(record.covered) == set(record.declared)
    assert backend_status_label(record) == "已验证"


def test_any_failure_blocks_verified() -> None:
    checks = dict(SEATBELT_CHECKS)
    checks["output_truncate"] = "fail: 未截断"
    record = evaluate(_record("seatbelt", checks))
    assert record.verified is False
    assert record.state == "failed"


def test_hand_edited_verified_flag_is_ignored(tmp_path: Path) -> None:
    """手改 JSON 把 verified 改成 true 不算数：读取时会按检查重算。"""
    path = tmp_path / "verified.json"
    path.write_text(
        json.dumps(
            {
                "backends": {
                    "seatbelt": {
                        "verified": True,
                        "verified_commit": "deadbee",
                        "checks": {"read_secret": "n/a: 没测"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    record = load_records(path)["seatbelt"]
    assert record.verified is False
    assert record.verified_commit is None


def test_write_record_recomputes_verified(tmp_path: Path) -> None:
    path = tmp_path / "verified.json"
    write_record(_record("seatbelt", {}, verified=True, verified_commit="abc1234"), path)
    record = load_records(path)["seatbelt"]
    assert record.verified is False
    assert record.state == "unverified"


# --------------------------------------------------------------------------- #
# 后端选择与 local 闸门
# --------------------------------------------------------------------------- #
def test_local_never_selected_as_verified(tmp_path: Path) -> None:
    path = tmp_path / "verified.json"
    write_record(_record("local", LOCAL_CHECKS), path)
    name, reason = resolve_backend_with_reason(path=path)
    assert name == "local"
    assert reason == "fallback", "local 只能兜底，不能算'已验证的最强后端'"


def test_verified_seatbelt_is_selected(tmp_path: Path) -> None:
    path = tmp_path / "verified.json"
    write_record(_record("seatbelt", SEATBELT_CHECKS, verified_commit="abc1234"), path)
    assert resolve_backend(path=path) == "seatbelt"
    assert resolve_backend_with_reason(path=path)[1] == "verified"


def test_create_sandbox_gate_cannot_be_bypassed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DEVAGENT_ALLOW_LOCAL", raising=False)
    with pytest.raises(ConfigError, match="DEVAGENT_ALLOW_LOCAL"):
        create_sandbox(tmp_path, run_id="t", backend="local")
    monkeypatch.setenv("DEVAGENT_ALLOW_LOCAL", "1")
    sandbox = create_sandbox(tmp_path, run_id="t", backend="local")
    assert sandbox.backend == "local"


def test_web_api_cannot_open_local_gate(tmp_path: Path, monkeypatch) -> None:
    """请求体里的 allow_local=true 不能替代 DEVAGENT_ALLOW_LOCAL=1。"""
    monkeypatch.delenv("DEVAGENT_ALLOW_LOCAL", raising=False)
    client = TestClient(create_app(RunManager(runs_dir=tmp_path / "runs")))
    response = client.post(
        "/api/runs",
        json={
            "requirement": "写个 hello",
            "provider": "mock",
            "dry_run": False,
            "allow_local": True,
        },
    )
    assert response.status_code == 400
    assert "DEVAGENT_ALLOW_LOCAL" in response.json()["detail"]


# --------------------------------------------------------------------------- #
# 通过率口径
# --------------------------------------------------------------------------- #
def _attempt(status: str) -> Attempt:
    return Attempt(status=status, steps=5, duration_s=1.0, tokens=100)


def _outcome(task_id: str, statuses: list[str], weight: float = 1.0) -> TaskOutcome:
    attempts = [_attempt(status) for status in statuses]
    if all(status == "pass" for status in statuses):
        status = "pass"
    elif all(status == "skip" for status in statuses):
        status = "skip"
    elif any(status == "pass" for status in statuses):
        status = "unstable"
    else:
        status = "fail"
    return TaskOutcome(
        task_id=task_id,
        status=status,
        weight=weight,
        attempts=attempts,
        tokens=sum(a.tokens for a in attempts),
    )


def _summary(results: list[TaskOutcome], **kwargs: object) -> EvalSummary:
    now = datetime.now(UTC)
    return EvalSummary(
        started_at=now,
        finished_at=now,
        provider="deepseek",
        model="deepseek-flash",
        results=results,
        env={"platform": "Darwin", "machine": "arm64", "languages": {}},
        **kwargs,  # type: ignore[arg-type]
    )


def test_single_run_rate_and_stable_task_rate_are_different() -> None:
    summary = _summary(
        [
            _outcome("a", ["pass", "pass", "fail"]),  # 单次 67%，任务级不稳定
            _outcome("b", ["pass", "pass", "pass"]),
        ]
    )
    assert summary.passed_attempts == 5
    assert summary.executed_attempts == 6
    assert summary.single_run_pass_rate == pytest.approx(0.8333, abs=1e-3)
    assert summary.stable_task_rate == 0.5
    assert summary.pass_count == 1
    assert summary.unstable_count == 1


def test_skip_not_in_any_denominator() -> None:
    summary = _summary(
        [
            _outcome("a", ["pass", "pass"]),
            _outcome("b", ["skip", "skip"]),
        ]
    )
    assert summary.executed_attempts == 2
    assert summary.single_run_pass_rate == 1.0
    assert summary.stable_task_rate == 1.0
    assert summary.weighted_score == 1.0, "跳过任务不能稀释加权得分"


def test_weighted_score_formula_excludes_skip() -> None:
    summary = _summary(
        [
            _outcome("a", ["pass"], weight=2.0),
            _outcome("b", ["fail"], weight=1.0),
            _outcome("c", ["skip"], weight=10.0),
        ]
    )
    assert summary.weighted_score == pytest.approx(2 / 3, abs=1e-3)


def test_report_states_both_rates_and_formula() -> None:
    text = render(_summary([_outcome("a", ["pass", "pass", "fail"])], jobs=2, repeat=3))
    assert "单次通过率" in text
    assert "稳定任务率" in text
    assert "Σ{w_i" in text
    assert "--jobs 2" in text
    assert "--repeat 3" in text


def test_report_marks_small_sample() -> None:
    text = render(_summary([_outcome("a", ["pass", "pass", "pass"])]))
    assert "样本小" in text


def test_report_does_not_mark_small_sample_at_five() -> None:
    text = render(_summary([_outcome("a", ["pass"] * 5)]))
    assert "样本小" not in text
