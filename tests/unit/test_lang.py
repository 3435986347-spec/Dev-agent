from __future__ import annotations

from pathlib import Path

import pytest

from devagent.errors import ConfigError
from devagent.lang.models import BinarySpec, Cmd, LanguageConfig
from devagent.lang.probe import (
    LanguageStatus,
    _parse_version,
    _version_at_least,
    probe_binary,
    probe_language,
)
from devagent.lang.registry import LanguageRegistry


def test_all_eleven_languages_load() -> None:
    registry = LanguageRegistry.load()
    assert len(registry.ids()) >= 11
    for expected in (
        "python", "javascript", "typescript", "java", "go", "rust",
        "c", "cpp", "csharp", "sql", "shell",
    ):
        assert expected in registry.ids(), f"缺少语言配置 {expected}"


def test_every_language_has_test_command_and_pitfalls() -> None:
    for config in LanguageRegistry.load().all():
        assert config.test is not None, f"{config.id} 没有 test 命令"
        assert config.pitfalls, f"{config.id} 没有 pitfalls"
        assert config.detect, f"{config.id} 没有 detect 规则"


def test_detect_python_project(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    config = LanguageRegistry.load().detect(tmp_path)
    assert config is not None and config.id == "python"


def test_detect_typescript_beats_javascript(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "src").mkdir()
    for index in range(3):
        (tmp_path / "src" / f"m{index}.ts").write_text("export {}\n", encoding="utf-8")
    config = LanguageRegistry.load().detect(tmp_path)
    assert config is not None and config.id == "typescript"


def test_detect_returns_none_for_empty_workspace(tmp_path: Path) -> None:
    assert LanguageRegistry.load().detect(tmp_path) is None


def test_broken_language_yaml_raises(tmp_path: Path) -> None:
    (tmp_path / "bad.yaml").write_text("id: x\ncommands: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        LanguageRegistry.load(tmp_path)


def test_command_for_unknown_suite_returns_none() -> None:
    config = LanguageConfig(id="x", display_name="X")
    assert config.command_for("nope") is None
    assert config.command_for("test") is None


def test_command_for_known_suite() -> None:
    config = LanguageConfig(
        id="x", display_name="X", test=Cmd(cmd="echo hi", timeout_s=5)
    )
    cmd = config.command_for("test")
    assert cmd is not None and cmd.cmd == "echo hi"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("v22.22.2", (22, 22, 2)),
        ("Apache Maven 3.9.16 (abc)", (3, 9, 16)),
        ("openjdk version \"17.0.20.1\"", (17, 0, 20)),
        ("no version here", None),
    ],
)
def test_parse_version(text: str, expected: tuple[int, ...] | None) -> None:
    assert _parse_version(text) == expected


@pytest.mark.parametrize(
    ("actual", "minimum", "ok"),
    [
        ((17,), "17.0", True),
        ((17, 0, 20), "17", True),
        ((11,), "17", False),
        ((22, 22, 2), "20", True),
        ((3, 9, 16), "3.8", True),
    ],
)
def test_version_compare(actual: tuple[int, ...], minimum: str, ok: bool) -> None:
    assert _version_at_least(actual, minimum) is ok


async def test_probe_finds_existing_binary() -> None:
    status = await probe_binary(BinarySpec(name="bash", version_cmd="bash --version"))
    assert status.found
    assert status.path
    assert status.version


async def test_probe_reports_missing_binary() -> None:
    status = await probe_binary(
        BinarySpec(name="definitely-not-a-real-cmd-xyz", install_hint="装它")
    )
    assert not status.found
    assert status.meets_min is False
    assert status.install_hint == "装它"


async def test_probe_marks_language_ready() -> None:
    config = LanguageRegistry.load().get("python")
    assert config is not None
    status = await probe_language(config)
    assert isinstance(status, LanguageStatus)
    assert status.id == "python"
    assert status.ready, f"python 工具链缺失: {status.missing}"


async def test_probe_marks_language_not_ready_when_toolchain_missing() -> None:
    config = LanguageConfig(
        id="ghost",
        display_name="Ghost",
        toolchain=[BinarySpec(name="ghost-lang-xyz", version_cmd="ghost-lang-xyz --v")],
    )
    status = await probe_language(config)
    assert not status.ready
    assert status.missing == ["ghost-lang-xyz"]


def test_no_hardcoded_language_branches_in_core() -> None:
    """核心代码里不允许出现 `== "python"` 这类分支——语言差异必须走配置。

    这是"语言即数据"的机器可检验版本：加一门语言只该新增 YAML，不改 Python。
    """
    import re

    root = Path(__file__).resolve().parents[2] / "src"
    pattern = re.compile(
        r'==\s*["\'](python|java|typescript|javascript|go|rust|csharp|cpp|sql|shell)["\']'
    )
    offenders: list[str] = []
    for path in root.rglob("*.py"):
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if line.lstrip().startswith("#"):
                continue
            if pattern.search(line):
                offenders.append(f"{path.relative_to(root)}:{lineno}")
    assert not offenders, f"发现硬编码语言判断: {offenders}"


async def test_probe_treats_broken_binary_as_missing(monkeypatch) -> None:
    """回归：命令存在但执行失败，不能算"就绪"。

    实测场景：rustup 的 shim 在 PATH 上，但隔离 HOME 里没有 default toolchain，
    `cargo --version` 退出码 1。早期实现只看 shutil.which，于是探测说"就绪"、
    真正执行时报 "could not choose a version of cargo to run"。
    """
    from devagent.lang.models import BinarySpec
    from devagent.lang.probe import probe_binary

    # 用一个"存在但必然失败"的命令：/usr/bin/false
    status = await probe_binary(
        BinarySpec(name="false", version_cmd="false --version", install_hint="n/a")
    )
    assert status.found is False
    assert status.meets_min is False
    assert "执行失败" in status.detail


async def test_probe_uses_sandbox_like_env(tmp_path, monkeypatch) -> None:
    """探测必须使用与沙箱相同的环境（隔离 HOME），否则会得出"可用"的假结论。"""
    import os
    import stat

    from devagent.lang.models import BinarySpec
    from devagent.lang.probe import probe_binary

    binary = tmp_path / "fakebin"
    binary.write_text("#!/bin/sh\necho \"home=$HOME\"\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    status = await probe_binary(
        BinarySpec(name="fakebin", version_cmd="fakebin", install_hint="n/a")
    )
    assert status.found is True
    assert status.version is not None
    home = os.path.expanduser("~")  # noqa: ASYNC240 - 测试里读一次环境变量可忽略
    assert home not in status.version, "探测用了宿主 HOME，与沙箱不一致"
