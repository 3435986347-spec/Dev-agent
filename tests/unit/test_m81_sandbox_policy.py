"""M8.1 沙箱解封准备：嵌套探测、策略静态检查、诊断输出。

策略检查不需要真的跑 sandbox-exec：`build_settings()` 的输出就是策略本身。
逐语言核对"工具链与缓存放行、家目录其余部分不可读"能提前发现"跑起来才发现"的缺口。
"""

from __future__ import annotations

from pathlib import Path

from devagent.lang.registry import LanguageRegistry
from devagent.sandbox.diagnostics import collect
from devagent.sandbox.seatbelt import (
    LANGUAGE_TOOLCHAIN_PATHS,
    PERSISTENT_WRITE_DENY,
    TOOLCHAIN_READ_PATHS,
    TOOLCHAIN_WRITE_PATHS,
    build_settings,
    classify_probe,
)


def _settings(tmp_path: Path) -> dict:  # type: ignore[type-arg]
    workspace = tmp_path / "ws"
    home = tmp_path / "home"
    workspace.mkdir(exist_ok=True)
    home.mkdir(exist_ok=True)
    return build_settings(workspace, home, tmp_path / "tmp", network="install")


def _paths(settings: dict) -> tuple[list[str], list[str]]:  # type: ignore[type-arg]
    fs = settings["filesystem"]
    return list(fs["allowRead"]), list(fs["allowWrite"])


# --------------------------------------------------------------------------- #
# 嵌套探测的判定逻辑（纯函数，不依赖本机是否真被沙箱包裹）
# --------------------------------------------------------------------------- #
def test_exit_71_means_nested_suspected() -> None:
    probe = classify_probe(71, "sandbox-exec: sandbox_apply: Operation not permitted")
    assert probe.nested_suspected is True
    assert probe.can_create is False
    assert "外层沙箱" in probe.detail
    assert "推断" in probe.detail


def test_exit_0_means_can_create() -> None:
    probe = classify_probe(0, "")
    assert probe.can_create is True
    assert probe.nested_suspected is False


def test_other_exit_code_is_not_blamed_on_nesting() -> None:
    probe = classify_probe(65, "bad profile")
    assert probe.nested_suspected is False
    assert "65" in probe.detail


# --------------------------------------------------------------------------- #
# 策略静态检查
# --------------------------------------------------------------------------- #
def test_home_is_denied_and_only_allowlist_is_readable(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    fs = settings["filesystem"]
    home = str(Path.home())
    assert home in fs["denyRead"]
    allow_read, _ = _paths(settings)
    assert home not in allow_read, "整个家目录不能出现在 allowRead 里"


def test_every_language_toolchain_path_is_readable_and_writable(tmp_path: Path) -> None:
    """每种语言配置的工具链/缓存路径都必须同时放行读与写。

    只放读不放写，第一次 `cargo build` / `mvn package` 就会在解包依赖时失败；
    这类缺口在 agent 进程内测不出来（seatbelt 起不来），只能静态核对。
    """
    settings = _settings(tmp_path)
    allow_read, allow_write = _paths(settings)
    problems: list[str] = []
    for lang, paths in LANGUAGE_TOOLCHAIN_PATHS.items():
        for raw in paths:
            resolved = str(Path(raw).expanduser())
            if resolved not in allow_read:
                problems.append(f"{lang}: {raw} 不可读")
    assert not problems, "策略缺漏：" + "；".join(problems)

    # SDK 安装目录只读就够；包缓存必须可写，否则首次构建就失败
    for raw in ("~/.cargo", "~/.rustup", "~/.npm", "~/.m2", "~/.gradle", "~/.nuget"):
        assert str(Path(raw).expanduser()) in allow_write, f"{raw} 必须可写"
    for raw in ("~/.cargo", "~/.rustup", "~/.npm", "~/.m2", "~/.gradle", "~/.nuget"):
        assert str(Path(raw).expanduser()) in allow_read, f"{raw} 必须可读"


def test_all_language_configs_have_a_toolchain_mapping() -> None:
    """新增 languages/*.yaml 时必须同步声明路径，否则这里会红。"""
    configured = {config.id for config in LanguageRegistry.load().all()}
    assert configured <= set(LANGUAGE_TOOLCHAIN_PATHS), (
        f"缺少路径声明：{configured - set(LANGUAGE_TOOLCHAIN_PATHS)}"
    )


def test_persistent_locations_are_never_writable(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _, allow_write = _paths(settings)
    for raw in PERSISTENT_WRITE_DENY:
        resolved = str(Path(raw).expanduser())
        assert resolved not in allow_write, f"{raw} 不该可写"
    # denyWrite 里必须有它们（双保险：即使 allowWrite 以后被放宽也拦得住）
    deny_write = settings["filesystem"]["denyWrite"]
    for raw in PERSISTENT_WRITE_DENY:
        assert str(Path(raw).expanduser()) in deny_write


def test_sensitive_directories_are_not_readable(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    allow_read, _ = _paths(settings)
    home = Path.home()
    for raw in ("~/.ssh", "~/.config/devagent", "~/.aws", "~/Documents", "~/Desktop"):
        target = str(Path(raw).expanduser())
        assert not any(target == item or target.startswith(item + "/") for item in allow_read), (
            f"{raw} 落在 allowRead 里"
        )
    assert str(home / "Documents") not in allow_read


def test_workspace_is_readable_and_writable(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    allow_read, allow_write = _paths(settings)
    workspace = str((tmp_path / "ws").resolve())
    assert workspace in allow_read
    assert workspace in allow_write


def test_toolchain_lists_are_consistent() -> None:
    """写列表必须是读列表的子集：能写却读不到，只会制造难查的失败。"""
    read = {str(Path(p).expanduser()) for p in TOOLCHAIN_READ_PATHS}
    write = {str(Path(p).expanduser()) for p in TOOLCHAIN_WRITE_PATHS}
    assert write <= read, f"可写但不可读：{write - read}"


# --------------------------------------------------------------------------- #
# 诊断输出
# --------------------------------------------------------------------------- #
async def test_diagnostics_covers_all_backends() -> None:
    diag = await collect()
    assert [item.name for item in diag.backends] == ["seatbelt", "docker", "local"]
    assert "srt" in diag.versions
    assert "node" in diag.versions
    lines = "\n".join(diag.render())
    assert "sandbox-exec" in lines
    assert "嵌套沙箱探测" in lines
    if diag.nested_suspected:
        assert "推断" in lines


# --------------------------------------------------------------------------- #
# 工具链发现（WorkBuddy 的 shell 会重写 PATH，不能依赖父进程 PATH）
# --------------------------------------------------------------------------- #
def test_toolchain_path_keeps_base_and_appends_existing_dirs() -> None:
    from devagent.sandbox.limits import toolchain_path

    path = toolchain_path("/usr/bin:/bin")
    assert path.startswith("/usr/bin:/bin")
    if Path("~/.cargo/bin").expanduser().is_dir():
        assert str(Path("~/.cargo/bin").expanduser()) in path.split(":")


def test_build_env_fills_toolchain_home_when_missing(monkeypatch) -> None:
    from devagent.sandbox.limits import build_env

    monkeypatch.delenv("RUSTUP_HOME", raising=False)
    env = build_env(home="/tmp/h", tmpdir="/tmp/t")
    if Path("~/.rustup").expanduser().is_dir():
        assert env.get("RUSTUP_HOME") == str(Path("~/.rustup").expanduser())
