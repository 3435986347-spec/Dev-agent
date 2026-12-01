"""CLI 冒烟：每个子命令至少跑一次（不联网、不调模型）。

为什么值得单独写：`cli.py` 是覆盖率最大的缺口，而它的分支大多是"参数解析 + 打印"，
用 CliRunner 跑一遍就能覆盖，比人工点一遍可靠。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from devagent.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _reset_logging():
    """CLI 会调用 configure_logging 改全局 structlog 配置，跑完必须还原。

    不还原的后果很具体：CliRunner 捕获的 stdout 关闭后，后续测试里任何
    `log.warning(...)` 都会抛 `ValueError: I/O operation on closed file`，
    表现为一堆看起来毫无关系的测试挂掉。
    """
    yield
    import structlog

    structlog.reset_defaults()


@pytest.fixture(autouse=True)
def _reset_logging():
    """CLI 会调用 configure_logging 改全局 structlog 配置，跑完必须还原。

    不还原的后果很具体：CliRunner 捕获的 stdout 关闭后，后续测试里任何
    `log.warning(...)` 都会抛 `ValueError: I/O operation on closed file`，
    表现为一堆看起来毫无关系的测试挂掉。
    """
    yield
    import structlog

    structlog.reset_defaults()


def test_help() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "run" in result.stdout


def test_languages_list(tmp_path: Path) -> None:
    result = runner.invoke(app, ["languages", "list"])
    assert result.exit_code == 0
    assert "python" in result.stdout


def test_languages_list_verify() -> None:
    result = runner.invoke(app, ["languages", "list", "--verify"])
    assert result.exit_code == 0
    assert "就绪" in result.stdout


def test_sandbox_backends() -> None:
    result = runner.invoke(app, ["sandbox", "backends"])
    assert result.exit_code == 0
    assert "默认后端" in result.stdout


def test_sandbox_doctor() -> None:
    result = runner.invoke(app, ["sandbox", "doctor"])
    assert result.exit_code == 0
    assert "local" in result.stdout


def test_evals_list() -> None:
    result = runner.invoke(app, ["evals", "list"])
    assert result.exit_code == 0
    assert "py-cli-calc" in result.stdout


def test_experiences_list() -> None:
    result = runner.invoke(app, ["experiences", "list"])
    assert result.exit_code == 0


def test_status_unknown_run(tmp_path: Path) -> None:
    result = runner.invoke(app, ["status", "no-such-run", "--runs-dir", str(tmp_path)])
    assert result.exit_code == 1


def test_review_missing_report(tmp_path: Path) -> None:
    result = runner.invoke(app, ["review", "no-such-run", "--runs-dir", str(tmp_path)])
    assert result.exit_code == 1


def test_verify_dod_unknown_run(tmp_path: Path) -> None:
    result = runner.invoke(app, ["verify-dod", "no-such-run", "--runs-dir", str(tmp_path)])
    assert result.exit_code == 1


def test_review_renders_report(tmp_path: Path) -> None:
    run_dir = tmp_path / "run-x" / "artifacts"
    run_dir.mkdir(parents=True)
    (run_dir / "review.json").write_text(
        json.dumps(
            {
                "verdict": "fail",
                "summary": "缺错误处理",
                "findings": [
                    {"severity": "blocker", "file": "a.py", "line": 3, "issue": "没处理空值"}
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    result = runner.invoke(app, ["review", "run-x", "--runs-dir", str(tmp_path)])
    assert result.exit_code == 2  # fail 用退出码 2
    assert "blocker" in result.stdout


def test_run_requires_requirement_or_task() -> None:
    result = runner.invoke(app, ["run", "--provider", "mock"])
    assert result.exit_code == 1


@pytest.mark.parametrize("command", ["doctor"])
def test_doctor(command: str) -> None:
    result = runner.invoke(app, [command])
    assert result.exit_code == 0
    assert "沙箱后端" in result.stdout
