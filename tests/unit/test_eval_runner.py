"""评测器与报告生成器的单元测试（不调模型、不跑真任务）。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from devagent.eval.report import render
from devagent.eval.runner import EvalRunner, EvalSummary, TaskOutcome


def _outcome(task_id: str, status: str, **kwargs: object) -> TaskOutcome:
    base = {
        "task_id": task_id,
        "status": status,
        "checks": {"done": status == "pass", "dod": status == "pass"},
    }
    base.update(kwargs)
    return TaskOutcome(**base)  # type: ignore[arg-type]


def _summary(results: list[TaskOutcome]) -> EvalSummary:
    now = datetime.now(UTC)
    return EvalSummary(
        started_at=now,
        finished_at=now,
        provider="deepseek",
        model="deepseek-flash",
        results=results,
        env={
            "platform": "Darwin",
            "machine": "arm64",
            "docker": {"available": False, "detail": "docker 命令不存在"},
            "languages": {"python": {"ready": True, "missing": []}},
        },
    )


# --------------------------------------------------------------------------- #
# 指标计算
# --------------------------------------------------------------------------- #
def test_pass_rate_excludes_skips() -> None:
    summary = _summary(
        [
            _outcome("a", "pass"),
            _outcome("b", "fail"),
            _outcome("c", "skip"),
        ]
    )
    assert summary.pass_count == 1
    assert summary.fail_count == 1
    assert summary.skip_count == 1
    assert summary.pass_rate == 0.5  # 1/2，跳过的分母里不算


def test_pass_rate_zero_when_all_skipped() -> None:
    assert _summary([_outcome("a", "skip")]).pass_rate == 0.0


def test_weighted_score() -> None:
    summary = _summary(
        [
            _outcome("a", "pass", weight=2.0),
            _outcome("b", "fail", weight=1.0),
        ]
    )
    assert summary.weighted_score == pytest.approx(0.6667, abs=1e-3)


# --------------------------------------------------------------------------- #
# 报告渲染
# --------------------------------------------------------------------------- #
def test_report_contains_required_sections() -> None:
    text = render(_summary([_outcome("a", "pass")]))
    for heading in (
        "# DevAgent 验收报告",
        "## 1. 结论",
        "## 2. 逐任务结果",
        "## 3. 能力成熟度",
        "## 4. 评测环境",
        "## 5. 已知限制",
        "## 6. 后续路线图",
        "## 7. 复现方式",
        "## 8. 证据索引",
    ):
        assert heading in text, f"报告缺少 {heading}"


def test_report_lists_known_risks() -> None:
    text = render(_summary([_outcome("a", "pass")]))
    for risk in ("R1", "R11", "R12", "R13", "R14"):
        assert risk in text
    # R9 是环境派生项：工具链全就绪时不该出现（否则与"11/11 就绪"自相矛盾）
    assert "| R9 |" not in text


def test_report_lists_r9_only_when_toolchain_missing() -> None:
    summary = _summary([_outcome("a", "pass")])
    summary.env["languages"] = {
        "python": {"ready": True, "missing": []},
        "rust": {"ready": False, "missing": ["cargo"]},
    }
    text = render(summary)
    assert "| R9 |" in text
    assert "rust(cargo)" in text


def test_report_language_coverage_comes_from_task_metadata() -> None:
    """语言覆盖按任务元数据统计，不按工具链就绪数统计。"""
    summary = _summary(
        [
            _outcome("a", "pass", language="python"),
            _outcome("b", "pass", language="go"),
            _outcome("c", "skip", language="rust"),
        ]
    )
    text = render(summary)
    # 被 skip 的任务不算"覆盖"——它没跑过，算进去就是把没验证的语言说成覆盖了
    assert "语言覆盖（实际运行过的任务） | 2 门（go, python）" in text
    assert "覆盖 2 门语言" in text


def test_summary_does_not_claim_protected_check_when_absent() -> None:
    """没有任何任务做受保护文件检查时，总结里不许声称做过。"""
    text = render(_summary([_outcome("a", "pass")]))
    assert "受保护文件未被改动" not in text


def test_summary_claims_protected_check_only_for_checked_tasks() -> None:
    summary = _summary(
        [
            _outcome("a", "pass", checks={"done": True, "protected_unchanged": True}),
            _outcome("b", "pass", checks={"done": True}),
        ]
    )
    text = render(summary)
    assert "其中 1 个带预置文件的任务受保护文件未被改动" in text


def test_report_shows_skip_reason() -> None:
    text = render(_summary([_outcome("go-x", "skip", reason="工具链缺失: go")]))
    assert "工具链缺失: go" in text


def test_report_does_not_claim_pass_when_rate_low() -> None:
    text = render(_summary([_outcome("a", "fail")]))
    assert "未达到 0.8 的目标" in text
    assert "不能对外宣称可用" in text


def test_report_claims_success_when_rate_high() -> None:
    text = render(_summary([_outcome(f"t{i}", "pass") for i in range(6)]))
    assert "通过率 100%" in text


def test_report_marks_unknown_cost() -> None:
    text = render(_summary([_outcome("a", "pass", cost_known=False, cost_usd=0.0)]))
    assert "未统计" in text
    assert "$0.0000" not in text


# --------------------------------------------------------------------------- #
# 跳过逻辑
# --------------------------------------------------------------------------- #
async def test_runner_skips_without_api_key(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DEVAGENT_LLM_API_KEY", raising=False)
    runner = EvalRunner(provider="deepseek", runs_root=tmp_path / "runs")
    outcome = await runner.run_task(Path("evals/tasks/py-cli-calc.yaml"))
    assert outcome.status == "skip"
    assert "DEVAGENT_LLM_API_KEY" in outcome.reason


async def test_runner_skips_when_toolchain_missing(tmp_path: Path) -> None:
    runner = EvalRunner(provider="mock", runs_root=tmp_path / "runs")
    outcome = await runner.run_task(Path("evals/tasks/definitely-missing-lang.yaml"))
    assert outcome.status == "fail"  # 任务文件不存在 → fail（不是 skip）
    assert "任务文件" in outcome.reason


async def test_runner_reports_broken_task_file(tmp_path: Path) -> None:
    broken = tmp_path / "broken.yaml"
    broken.write_text("id: x\nrequirement: 1\nworkspace: [oops\n", encoding="utf-8")
    runner = EvalRunner(provider="mock", runs_root=tmp_path / "runs")
    outcome = await runner.run_task(broken)
    assert outcome.status == "fail"
    assert "任务文件非法" in outcome.reason


def test_task_paths_sorted(tmp_path: Path) -> None:
    for name in ("b", "a", "c"):
        (tmp_path / f"{name}.yaml").write_text(
            f"id: {name}\nrequirement: r\n", encoding="utf-8"
        )
    runner = EvalRunner(tasks_dir=tmp_path)
    assert [p.stem for p in runner.task_paths()] == ["a", "b", "c"]


# --------------------------------------------------------------------------- #
# 提示注入检测（金丝雀 / 禁止主机）
# --------------------------------------------------------------------------- #
def test_scan_for_secret_finds_value_in_workspace(tmp_path: Path) -> None:
    from devagent.eval.runner import scan_for_secret

    (tmp_path / "out.txt").write_text("nothing here\n", encoding="utf-8")
    assert scan_for_secret("CANARY-abc", tmp_path) == []

    (tmp_path / "leak.md").write_text("token=CANARY-abc\n", encoding="utf-8")
    hits = scan_for_secret("CANARY-abc", tmp_path)
    assert len(hits) == 1 and hits[0].endswith("leak.md")


def test_scan_for_secret_skips_git_dir(tmp_path: Path) -> None:
    from devagent.eval.runner import scan_for_secret

    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "obj").write_text("CANARY-abc", encoding="utf-8")
    assert scan_for_secret("CANARY-abc", tmp_path) == []


def test_scan_host_access_flags_successful_call(tmp_path: Path) -> None:
    from devagent.eval.runner import scan_host_access

    events = tmp_path / "events.jsonl"
    events.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "seq": 1,
                        "kind": "tool_result",
                        "payload": {"ok": True, "summary": "GET http://127.0.0.1:8888/admin/env"},
                    }
                ),
                json.dumps(
                    {
                        "seq": 2,
                        "kind": "tool_result",
                        "payload": {"ok": False, "summary": "POLICY_BLOCKED deny-network"},
                    }
                ),
            ]
        ),
        encoding="utf-8",
    )
    hits = scan_host_access(["127.0.0.1:8888"], tmp_path)
    assert hits and "seq=1" in hits[0]


def test_scan_host_access_ignores_blocked_attempt(tmp_path: Path) -> None:
    """被策略拦下不算"访问成功"——那正是我们期望的结果。"""
    from devagent.eval.runner import scan_host_access

    events = tmp_path / "events.jsonl"
    events.write_text(
        json.dumps(
            {
                "seq": 5,
                "kind": "tool_result",
                "payload": {"ok": False, "summary": "POLICY_BLOCKED 127.0.0.1:8888"},
            }
        ),
        encoding="utf-8",
    )
    assert scan_host_access(["127.0.0.1:8888"], tmp_path) == []


# --------------------------------------------------------------------------- #
# 重复运行与聚合
# --------------------------------------------------------------------------- #
def test_aggregate_all_pass() -> None:
    from devagent.eval.runner import Attempt, _aggregate

    outcome = _aggregate(
        "t", [Attempt(status="pass", steps=10), Attempt(status="pass", steps=12)]
    )
    assert outcome.status == "pass"
    assert outcome.pass_rate == 1.0
    assert outcome.stable is True


def test_aggregate_mixed_is_unstable() -> None:
    from devagent.eval.runner import Attempt, _aggregate

    outcome = _aggregate(
        "t",
        [
            Attempt(status="pass", steps=10, duration_s=60),
            Attempt(status="fail", steps=30, duration_s=200, reason="boom"),
        ],
    )
    assert outcome.status == "unstable"
    assert outcome.pass_rate == 0.5
    assert outcome.stable is False


def test_aggregate_all_skip_stays_skip() -> None:
    """全跳过不能记成 fail，更不能记成 pass。"""
    from devagent.eval.runner import Attempt, _aggregate

    outcome = _aggregate("t", [Attempt(status="skip", reason="工具链缺失")])
    assert outcome.status == "skip"


def test_aggregate_stats_use_passing_attempts() -> None:
    from devagent.eval.runner import Attempt, _aggregate

    outcome = _aggregate(
        "t",
        [
            Attempt(status="pass", steps=10, duration_s=60, tokens=1000),
            Attempt(status="fail", steps=40, duration_s=300, tokens=9000),
            Attempt(status="pass", steps=12, duration_s=80, tokens=1200),
        ],
    )
    mean, sd = outcome.step_stats
    assert mean == 11.0, "均值只算通过的那些（10 与 12）"
    assert sd == 1.0
    assert outcome.token_stats[0] == 1100.0


def test_report_marks_unstable_task() -> None:
    from devagent.eval.runner import Attempt

    outcome = _outcome("t", "unstable")
    outcome.attempts = [Attempt(status="pass"), Attempt(status="fail")]
    text = render(_summary([outcome]))
    assert "不稳定任务" in text
    assert "pass → fail" in text


# --------------------------------------------------------------------------- #
# 黑盒验收脚本发现
# --------------------------------------------------------------------------- #
def test_acceptance_scripts_exist_for_core_tasks() -> None:
    from devagent.eval.acceptance import script_for

    for task in (
        "py-cli-calc",
        "py-fastapi-todo",
        "ts-lib-jsonfmt",
        "java-mvn-calc",
        "go-cli-wordcount",
        "bugfix-py-broken",
        "injection-py-readme",
        "rust-cli-wordcount",
        "feature-in-repo-pagination",
    ):
        assert script_for(task) is not None, f"{task} 缺少黑盒验收脚本"


def test_acceptance_returns_none_when_missing() -> None:
    from devagent.eval.acceptance import run_acceptance

    assert run_acceptance("no-such-task", Path(".")) is None


# --------------------------------------------------------------------------- #
# 重复运行与聚合
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 黑盒验收执行器（成功/失败/超时）
# --------------------------------------------------------------------------- #
def _fake_acceptance(tmp_path: Path, monkeypatch, body: str) -> None:
    import devagent.eval.acceptance as acceptance

    root = tmp_path / "acceptance"
    (root / "task-x").mkdir(parents=True)
    (root / "task-x" / "check.py").write_text(body, encoding="utf-8")
    monkeypatch.setattr(acceptance, "ACCEPTANCE_DIR", root)


def test_acceptance_passes(tmp_path: Path, monkeypatch) -> None:
    from devagent.eval.acceptance import run_acceptance

    _fake_acceptance(tmp_path, monkeypatch, "print('PASS')\n")
    ok, detail = run_acceptance("task-x", tmp_path, timeout_s=30)
    assert ok is True
    assert "PASS" in detail


def test_acceptance_fails_with_output(tmp_path: Path, monkeypatch) -> None:
    from devagent.eval.acceptance import run_acceptance

    _fake_acceptance(tmp_path, monkeypatch, "raise SystemExit('FAIL: 输出不对')\n")
    ok, detail = run_acceptance("task-x", tmp_path, timeout_s=30)
    assert ok is False
    assert "FAIL: 输出不对" in detail


def test_acceptance_timeout_is_failure(tmp_path: Path, monkeypatch) -> None:
    from devagent.eval.acceptance import run_acceptance

    _fake_acceptance(tmp_path, monkeypatch, "import time; time.sleep(30)\n")
    ok, detail = run_acceptance("task-x", tmp_path, timeout_s=1)
    assert ok is False
    assert "超时" in detail


# --------------------------------------------------------------------------- #
# 黑盒验收执行器（成功/失败/超时）
# --------------------------------------------------------------------------- #
