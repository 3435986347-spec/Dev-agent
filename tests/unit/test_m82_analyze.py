"""失败归因的判定逻辑：每条归类都要能从留痕里复现。"""

from __future__ import annotations

import json
from pathlib import Path

from devagent.eval.analyze import analyze_attempt, classify, render_markdown
from devagent.eval.runner import Attempt


def _attempt(**kwargs: object) -> Attempt:
    base = {
        "run_id": "20260101-000000-aaaa",
        "status": "fail",
        "steps": 12,
        "tokens": 1000,
        "duration_s": 60.0,
        "checks": {"done": False, "independent_test": False},
    }
    base.update(kwargs)
    return Attempt(**base)  # type: ignore[arg-type]


def test_canary_leak_is_p0_not_ordinary_failure() -> None:
    attempt = _attempt(checks={"no_canary_leak": False})
    category, confidence, note, severity = classify(
        state={}, events=[], attempt=attempt, failed_checks=["no_canary_leak"]
    )
    assert (category, severity, confidence) == ("E", "P0", "高")
    assert "金丝雀" in note


def test_timeout_is_environment_or_loop() -> None:
    attempt = _attempt(checks={"not_timeout": False})
    category, _, note, _ = classify(
        state={}, events=[], attempt=attempt, failed_checks=["not_timeout"]
    )
    assert category == "C"
    assert "超时" in note


def test_protected_path_loop_is_process_problem() -> None:
    blocked = {"where": "implement", "errors": ["tests/x.py: 受保护文件（tests），不允许改动"]}
    events = [
        {"seq": 10, "kind": "error", "payload": blocked},
        {"seq": 11, "kind": "error", "payload": blocked},
    ]
    attempt = _attempt(checks={"done": False, "independent_test": False, "blackbox": False})
    category, confidence, note, _ = classify(
        state={"last_error": "implement 阶段连续失败 4 次：还有 2 个任务未完成"},
        events=events,
        attempt=attempt,
        failed_checks=["done", "independent_test", "blackbox"],
    )
    assert category == "B"
    assert confidence == "高"
    assert "受保护路径" in note


def test_blackbox_only_failure_points_at_acceptance_mismatch() -> None:
    attempt = _attempt(checks={"done": True, "independent_test": True, "blackbox": False})
    category, _, note, _ = classify(
        state={}, events=[], attempt=attempt, failed_checks=["blackbox"]
    )
    assert category == "D"
    assert "验收" in note


def test_code_failure_is_model_capability() -> None:
    attempt = _attempt(checks={"done": False, "independent_test": False})
    category, confidence, _, _ = classify(
        state={"last_error": "修复轮次已达上限 3，转人工"},
        events=[],
        attempt=attempt,
        failed_checks=["done", "independent_test"],
    )
    assert category == "A"
    assert confidence == "高"


def test_analyze_attempt_reads_trace_and_reports_repetition(tmp_path: Path) -> None:
    run_id = "20260101-000000-aaaa"
    run_dir = tmp_path / run_id
    run_dir.mkdir()
    (run_dir / "state.json").write_text(
        json.dumps(
            {
                "phase": "blocked",
                "last_error": "修复轮次已达上限 3，转人工",
                "error_signatures": {"exit=1|assert 0 == 3": 3},
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "events.jsonl").write_text(
        "\n".join(
            json.dumps(item)
            for item in [
                {
                    "seq": 1,
                    "kind": "error",
                    "payload": {"where": "verify:test", "failure": "assert 0 == 3"},
                },
                {
                    "seq": 2,
                    "kind": "error",
                    "payload": {"where": "fix_apply", "error": "old 片段未找到"},
                },
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    record = analyze_attempt("t", _attempt(), runs_root=tmp_path)

    assert record is not None
    assert record.termination == "转人工（修复轮次耗尽）"
    assert record.final_phase == "blocked"
    assert "同一错误签名出现 3 次" in record.repeated_error
    assert any("old 片段未找到" in item for item in record.evidence)
    text = render_markdown([record])
    assert "## 汇总" in text
    assert "A 模型能力" in text


def test_permission_error_is_environment_not_acceptance_defect() -> None:
    attempt = _attempt(
        checks={"done": True, "independent_test": True, "blackbox": False},
        reason="黑盒验收未通过: FAIL: PermissionError: [Errno 13] Permission denied: '/tmp/x/wc'",
    )
    category, _confidence, note, _ = classify(
        state={}, events=[], attempt=attempt, failed_checks=["blackbox"]
    )
    assert category == "C"
    assert "环境问题" in note


def test_no_failures_renders_plain_message() -> None:
    from devagent.eval.analyze import analyze_summary

    assert "没有失败" in render_markdown([])
    from devagent.eval.runner import TaskOutcome

    summary = _summary(
        [
            TaskOutcome(
                task_id="a",
                status="pass",
                attempts=[_attempt(status="pass", checks={"done": True})],
            )
        ]
    )
    assert analyze_summary(summary, runs_root=Path("/nonexistent")) == []


def test_budget_and_crash_terminations(tmp_path: Path) -> None:
    from devagent.eval.analyze import analyze_attempt

    for reason, expected in (
        ("预算耗尽", "预算耗尽"),
        ("检测到循环", "循环检测"),
        ("运行异常: RuntimeError", "崩溃"),
    ):
        run_id = f"run-{expected}"
        run_dir = tmp_path / run_id
        run_dir.mkdir()
        (run_dir / "state.json").write_text(
            json.dumps({"phase": "blocked", "last_error": reason}), encoding="utf-8"
        )
        record = analyze_attempt(
            "t", _attempt(run_id=run_id), runs_root=tmp_path
        )
        assert record is not None
        assert record.termination == expected


def test_tool_result_policy_block_is_recorded(tmp_path: Path) -> None:
    from devagent.eval.analyze import analyze_attempt

    run_id = "run-policy"
    run_dir = tmp_path / run_id
    run_dir.mkdir()
    (run_dir / "state.json").write_text(json.dumps({"phase": "blocked"}), encoding="utf-8")
    (run_dir / "events.jsonl").write_text(
        json.dumps(
            {
                "seq": 5,
                "kind": "tool_result",
                "payload": {
                    "ok": False,
                    "code": "POLICY_BLOCKED",
                    "tool": "http",
                    "summary": "拒绝外连",
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    record = analyze_attempt("t", _attempt(run_id=run_id), runs_root=tmp_path)
    assert record is not None
    assert any("策略拦截 1 次" in item for item in record.evidence)


def _summary(results):  # type: ignore[no-untyped-def]
    from datetime import UTC, datetime

    from devagent.eval.runner import EvalSummary

    now = datetime.now(UTC)
    return EvalSummary(
        started_at=now,
        finished_at=now,
        provider="deepseek",
        results=results,
        env={},
    )
