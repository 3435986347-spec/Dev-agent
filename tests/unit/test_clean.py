"""清理计划：默认只预览、删除范围不出根目录、保留最近 N 个。"""

from __future__ import annotations

from pathlib import Path

from devagent.core.clean import human_size, plan_cleanup


def _make_run(root: Path, name: str, size: int = 10) -> Path:
    run = root / name
    (run / "workspace").mkdir(parents=True)
    (run / "workspace" / "f.txt").write_text("x" * size, encoding="utf-8")
    return run


def test_plan_is_read_only_by_default(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _make_run(runs, "a")
    plan = plan_cleanup(runs)
    assert len(plan.entries) == 1
    assert plan.total_size > 0
    assert (runs / "a").is_dir(), "plan_cleanup 不能删东西"


def test_execute_removes_only_planned_dirs(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _make_run(runs, "20260101-000000-aaaa")
    _make_run(runs, "20260102-000000-bbbb")
    plan = plan_cleanup(runs, keep_last=1)
    assert [entry.path.name for entry in plan.entries] == ["20260101-000000-aaaa"]
    removed, freed, errors = plan.execute()
    assert (removed, errors) == (1, [])
    assert freed > 0
    assert not (runs / "20260101-000000-aaaa").exists()
    assert (runs / "20260102-000000-bbbb").is_dir()


def test_refuses_home_directory() -> None:
    plan = plan_cleanup(Path.home())
    assert plan.entries == []
    assert plan.errors and "拒绝清理" in plan.errors[0]


def test_refuses_symlink_escaping_root(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    (runs / "evil").symlink_to(outside, target_is_directory=True)
    plan = plan_cleanup(runs)
    assert plan.entries == [], "符号链接不能被当作运行目录"


def test_missing_runs_dir_reports_error(tmp_path: Path) -> None:
    plan = plan_cleanup(tmp_path / "nope")
    assert plan.entries == []
    assert plan.errors


def test_results_cleanup_keeps_latest(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    results = tmp_path / "results"
    results.mkdir()
    (results / "latest.json").write_text("{}", encoding="utf-8")
    (results / "old.json").write_text("{}", encoding="utf-8")
    plan = plan_cleanup(runs, include_results=True, results_dir=results)
    assert [entry.path.name for entry in plan.entries] == ["old.json"]


def test_human_size() -> None:
    assert human_size(0) == "0B"
    assert human_size(2048) == "2.0KB"
    assert human_size(3 * 1024 * 1024) == "3.0MB"
