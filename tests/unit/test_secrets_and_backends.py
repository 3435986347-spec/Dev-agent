"""密钥加载、后端注册表、seatbelt 策略生成、local 闸门。

这几块的共同点：**错了不会立刻报错，只会静默变弱**。
所以每条都要有测试，而不是"跑起来看着没问题"。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from devagent.config.secrets import (
    SecretFileError,
    apply_env_file,
    check_permissions,
    load_env_file,
)
from devagent.sandbox.backends import (
    BackendRecord,
    load_records,
    resolve_backend,
    write_record,
)
from devagent.sandbox.seatbelt import build_settings


# --------------------------------------------------------------------------- #
# 密钥文件
# --------------------------------------------------------------------------- #
def _write_env(path: Path, text: str, mode: int) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def test_permissions_0600_is_safe(tmp_path: Path) -> None:
    target = _write_env(tmp_path / "env", "A=1\n", 0o600)
    safe, detail = check_permissions(target)
    assert safe, detail


def test_permissions_0644_is_flagged(tmp_path: Path) -> None:
    target = _write_env(tmp_path / "env", "A=1\n", 0o644)
    safe, detail = check_permissions(target)
    assert not safe
    assert "过宽" in detail


def test_strict_mode_raises_on_open_permissions(tmp_path: Path) -> None:
    target = _write_env(tmp_path / "env", "A=1\n", 0o644)
    with pytest.raises(SecretFileError):
        load_env_file(target, strict=True)


def test_parse_supports_export_quotes_and_comments(tmp_path: Path) -> None:
    target = _write_env(
        tmp_path / "env",
        "# 注释\nexport DEVAGENT_LLM_API_KEY='sk-x'\nDEVAGENT_LLM_MODEL=\"deepseek-flash\"\n\n",
        0o600,
    )
    values = load_env_file(target)
    assert values == {"DEVAGENT_LLM_API_KEY": "sk-x", "DEVAGENT_LLM_MODEL": "deepseek-flash"}


def test_missing_file_is_not_an_error(tmp_path: Path) -> None:
    assert load_env_file(tmp_path / "nope") == {}


def test_apply_env_file_does_not_override_process_env(tmp_path: Path, monkeypatch) -> None:
    target = _write_env(
        tmp_path / "env",
        "DEVAGENT_TEST_A=from_file\nDEVAGENT_TEST_B=from_file\n",
        0o600,
    )
    monkeypatch.setenv("DEVAGENT_TEST_A", "from_process")
    monkeypatch.delenv("DEVAGENT_TEST_B", raising=False)

    applied = apply_env_file(target)

    assert os.environ["DEVAGENT_TEST_A"] == "from_process", "进程环境变量必须优先"
    assert os.environ["DEVAGENT_TEST_B"] == "from_file"
    assert applied == ["DEVAGENT_TEST_B"]


# --------------------------------------------------------------------------- #
# 后端注册表
# --------------------------------------------------------------------------- #
def test_resolve_backend_falls_back_to_local(tmp_path: Path) -> None:
    assert resolve_backend(path=tmp_path / "none.json") == "local"


_SEATBELT_PASS = {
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


def test_resolve_backend_prefers_verified_strongest(tmp_path: Path) -> None:
    path = tmp_path / "verified.json"
    write_record(BackendRecord(name="local", checks={"timeout_kill": "pass"}), path)
    write_record(BackendRecord(name="seatbelt", checks=_SEATBELT_PASS), path)
    assert resolve_backend(path=path) == "seatbelt"


def test_unverified_backend_is_not_selected(tmp_path: Path) -> None:
    path = tmp_path / "verified.json"
    write_record(BackendRecord(name="seatbelt", verified=False), path)
    write_record(BackendRecord(name="local", verified=True), path)
    assert resolve_backend(path=path) == "local"


def test_record_roundtrip_keeps_checks(tmp_path: Path) -> None:
    path = tmp_path / "verified.json"
    write_record(
        BackendRecord(
            name="local",
            verified=True,
            verified_at="2026-12-01T00:00:00+00:00",
            verified_commit="abc1234",
            checks={"timeout_kill": "pass", "read_secret": "n/a: 不适用"},
        ),
        path,
    )
    record = load_records(path)["local"]
    # local 声明无隔离能力，verified 永远是 False（M8.0 语义修正）
    assert record.verified is False
    assert record.state == "no_isolation"
    assert record.baseline_ok is True
    assert record.checks["read_secret"].startswith("n/a")


def test_explicit_backend_wins(tmp_path: Path) -> None:
    assert resolve_backend("docker", path=tmp_path / "none.json") == "docker"


# --------------------------------------------------------------------------- #
# seatbelt 策略生成
# --------------------------------------------------------------------------- #
def test_settings_deny_home_but_allow_workspace(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    home = tmp_path / "home"
    workspace.mkdir()
    home.mkdir()

    settings = build_settings(workspace, home, tmp_path / "tmp")

    filesystem = settings["filesystem"]
    assert str(Path.home()) in filesystem["denyRead"], "必须默认拒绝整个家目录"
    assert str(workspace.resolve()) in filesystem["allowRead"]
    assert str(workspace.resolve()) in filesystem["allowWrite"]
    assert str(Path("~/.ssh").expanduser()) in filesystem["denyWrite"]


def test_settings_network_off_by_default(tmp_path: Path) -> None:
    settings = build_settings(tmp_path, tmp_path, tmp_path)
    assert settings["network"]["allowedDomains"] == [], "默认必须完全断网"


def test_settings_install_profile_allows_registries(tmp_path: Path) -> None:
    settings = build_settings(tmp_path, tmp_path, tmp_path, network="install")
    domains = settings["network"]["allowedDomains"]
    assert "pypi.org" in domains
    assert "registry.npmjs.org" in domains
    assert "example.com" not in domains


def test_settings_are_json_serialisable(tmp_path: Path) -> None:
    settings = build_settings(tmp_path, tmp_path, tmp_path, network="install")
    json.dumps(settings)  # 不能有 Path 对象漏进去


def test_key_directory_is_not_readable(tmp_path: Path) -> None:
    """密钥目录（~/.config/devagent）必须落在 denyRead 的范围内。

    家目录被整体 deny，allowRead 里只放行工具链路径，所以 ~/.config 天然不可读。
    这条测试守的是"别哪天顺手把 ~/.config 加进 allowRead"。
    """
    settings = build_settings(tmp_path, tmp_path, tmp_path)
    allowed = settings["filesystem"]["allowRead"]
    config_dir = str(Path("~/.config/devagent").expanduser())
    assert not any(config_dir.startswith(item) for item in allowed)
