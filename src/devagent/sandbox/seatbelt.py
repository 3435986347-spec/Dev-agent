"""Seatbelt 后端：用 macOS 的 `sandbox-exec` 做系统级文件与网络限制。

实现方式：**不自己写 Seatbelt 策略**，而是复用 Anthropic 的 sandbox-runtime
（npm 包 `@anthropic-ai/sandbox-runtime`，命令 `srt`）。理由是策略文件里那些
`(allow file-read* (subpath ...))` 的细节一旦写错，最可能的失败形态是"看起来在跑、
其实没限制"——这类错误不该由我们手写。

`srt` 在 macOS 上做的就是：生成 Seatbelt 配置 → 调 `sandbox-exec` → 起本地代理
按域名白名单过滤网络。我们只负责：把"允许读哪里、允许写哪里、允许连哪些域名"
翻译成它的 settings JSON。

**能力边界（写进 README 与报告，不粉饰）**：
- 与宿主共享内核，不是虚拟机/容器级隔离；
- macOS 没有 cgroup，内存与进程数是**看门狗式**限制（周期采样 + 超限杀进程组），
  不是硬上限；
- 网络隔离依赖 srt 的代理，只有走代理的流量受控。
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

import structlog

from devagent.sandbox.base import ExecResult, SandboxError, SandboxInfo
from devagent.sandbox.local import LocalSandbox

log = structlog.get_logger(__name__)

# 依赖安装阶段允许访问的包仓库（按语言）。运行/测试阶段一律为空 = 完全断网。
INSTALL_DOMAINS: tuple[str, ...] = (
    # Python
    "pypi.org",
    "files.pythonhosted.org",
    "astral.sh",
    # Node
    "registry.npmjs.org",
    "registry.yarnpkg.com",
    # Maven / Gradle
    "repo.maven.apache.org",
    "repo1.maven.org",
    "plugins.gradle.org",
    # Go
    "proxy.golang.org",
    "sum.golang.org",
    "storage.googleapis.com",
    # Rust
    "index.crates.io",
    "static.crates.io",
    # .NET
    "api.nuget.org",
    # 通用（部分工具会拉 release / tarball）
    "github.com",
    "objects.githubusercontent.com",
    "codeload.github.com",
)

# 系统只读路径：不给的话连 /bin/sh 都起不来
SYSTEM_READ_PATHS: tuple[str, ...] = (
    "/usr",
    "/bin",
    "/sbin",
    "/System",
    "/Library",
    "/private/etc",
    "/private/var/db",
    "/opt/homebrew",
    "/dev",
    "/tmp",  # noqa: S108 - 这是**要放行的系统路径**，不是用来创建临时文件
    "/private/tmp",
)

# 工具链位置：装在用户目录下，而家目录整体被 deny，需要单独放行
TOOLCHAIN_READ_PATHS: tuple[str, ...] = (
    "~/.local/go",
    "~/.cargo",
    "~/.rustup",
    "~/.dotnet",
    "~/.local/share/uv",
    "~/.cache/uv",
    "~/Library/Caches/ms-playwright",
    "~/Library/Caches/uv",
)

# 持久化位置：明确禁止写入，防止沙箱里的东西留到下次开机还在
PERSISTENT_WRITE_DENY: tuple[str, ...] = (
    "~/.zshrc",
    "~/.bashrc",
    "~/.zprofile",
    "~/.bash_profile",
    "~/.ssh",
    "~/.config",
    "~/Library/LaunchAgents",
    "~/Library/LaunchDaemons",
    "~/Library/Application Support",
)


def find_srt() -> str | None:
    """找 `srt` 可执行文件。"""
    found = shutil.which("srt")
    if found:
        return found
    for candidate in (
        Path("~/.local/npm-global/bin/srt").expanduser(),
        Path("/opt/homebrew/bin/srt"),
        Path("/usr/local/bin/srt"),
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def build_settings(
    workspace: Path,
    home: Path,
    tmpdir: Path,
    *,
    network: str | None = None,
) -> dict[str, Any]:
    """生成 srt 的 settings。`network` 取 "install" 时放行包仓库，其余一律断网。"""
    allow_read = [
        str(workspace.resolve()),
        str(home),
        str(tmpdir),
        *SYSTEM_READ_PATHS,
        *(str(Path(p).expanduser()) for p in TOOLCHAIN_READ_PATHS),
    ]
    allowed_domains = list(INSTALL_DOMAINS) if network == "install" else []
    return {
        "filesystem": {
            # 先拒绝整个家目录，再按需放行——"默认不可读"比"默认可读"安全
            "denyRead": [str(Path.home())],
            "allowRead": allow_read,
            # 写入是 allow-only：不写进 allowWrite 就写不了
            "allowWrite": [str(workspace.resolve()), str(home), str(tmpdir)],
            "denyWrite": [str(Path(p).expanduser()) for p in PERSISTENT_WRITE_DENY],
        },
        "network": {
            "allowedDomains": allowed_domains,
            "deniedDomains": [],
        },
    }


class SeatbeltSandbox(LocalSandbox):
    """在 LocalSandbox 外面再套一层 `srt`。"""

    backend = "seatbelt"
    verified = False

    def __init__(
        self,
        workspace: Path,
        *,
        run_id: str = "run",
        temp_root: Path | None = None,
        srt_path: str | None = None,
    ) -> None:
        super().__init__(workspace, run_id=run_id, temp_root=temp_root)
        self._srt = srt_path or find_srt()
        self._settings_dir: Path | None = None
        self._base_settings: dict[str, Any] = {}

    # ------------------------------------------------------------------ #
    @classmethod
    async def probe(cls) -> tuple[bool, str]:
        """探测 seatbelt 是否真的能用。

        只看 `srt` 在不在是不够的：本机实测 `srt` 装好了，但 `sandbox_apply`
        被系统拒绝（exit 71），每条命令都会失败。所以必须真的跑一次。
        """
        srt = find_srt()
        if srt is None:
            return False, "未找到 srt（安装：npm i -g @anthropic-ai/sandbox-runtime）"
        with tempfile.TemporaryDirectory(prefix="devagent-sb-probe-") as scratch:
            settings = Path(scratch) / "settings.json"
            settings.write_text(
                json.dumps(
                    {
                        "filesystem": {
                            "denyRead": [],
                            "allowRead": [scratch],
                            "allowWrite": [scratch],
                            "denyWrite": [],
                        },
                        "network": {"allowedDomains": [], "deniedDomains": []},
                    }
                ),
                encoding="utf-8",
            )
            import asyncio

            try:
                process = await asyncio.create_subprocess_exec(
                    srt,
                    "--settings",
                    str(settings),
                    "/bin/echo",
                    "probe",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await asyncio.wait_for(process.communicate(), 20)
            except (OSError, TimeoutError) as exc:
                return False, f"无法执行 srt: {exc}"
            if process.returncode == 0:
                return True, f"srt {srt} 可用"
            detail = (stderr or stdout).decode("utf-8", errors="replace").strip()[:200]
            return False, f"srt 退出码 {process.returncode}: {detail}"

    async def start(self) -> None:
        if self._srt is None:
            raise SandboxError(
                "seatbelt 后端不可用：未找到 srt。"
                "安装：npm i -g @anthropic-ai/sandbox-runtime"
            )
        ok, detail = await self.probe()
        if not ok:
            # 启动就失败，比让每条命令都返回 exit 71 好——后者会被误读成"命令失败"
            raise SandboxError(f"seatbelt 后端不可用：{detail}")
        await super().start()
        assert self._home is not None and self._tmp is not None
        self._settings_dir = Path(tempfile.mkdtemp(prefix="devagent-srt-", dir=str(self._tmp)))
        self._base_settings = build_settings(self._workspace, self._home, self._tmp)

    async def stop(self) -> None:
        await super().stop()

    # ------------------------------------------------------------------ #
    async def exec(
        self,
        cmd: str | list[str],
        *,
        cwd: str = ".",
        timeout_s: float | None = None,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        network: str | None = None,
    ) -> ExecResult:
        self._network = network
        return await super().exec(
            cmd, cwd=cwd, timeout_s=timeout_s, env=env, stdin=stdin, network=network
        )

    def _build_argv(self, cmd: str | list[str], network: str | None) -> list[str]:
        """把命令包成 `srt --settings <file> -c <cmd>`。"""
        assert self._settings_dir is not None, "start() 未完成"
        settings = build_settings(
            self._workspace,
            self._home or self._workspace,
            self._tmp or self._workspace,
            network=network,
        )
        digest = abs(hash(json.dumps(settings, sort_keys=True))) % 10**8
        target = self._settings_dir / f"settings-{digest}.json"
        if not target.exists():
            target.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
        if isinstance(cmd, str):
            return [self._srt or "srt", "--settings", str(target), "-c", cmd]
        return [self._srt or "srt", "--settings", str(target), *cmd]

    def info(self) -> SandboxInfo:
        base = super().info()
        return SandboxInfo(
            backend=self.backend,
            available=True,
            detail=f"srt={self._srt}；共享内核，无内存硬限制（看门狗式）",
            workspace=base.workspace,
            warnings=[
                "与宿主共享内核，不是容器/虚拟机级隔离",
                "macOS 无 cgroup：内存与进程数只能周期采样后杀进程组",
            ],
        )


__all__ = [
    "INSTALL_DOMAINS",
    "PERSISTENT_WRITE_DENY",
    "SYSTEM_READ_PATHS",
    "TOOLCHAIN_READ_PATHS",
    "SeatbeltSandbox",
    "build_settings",
    "find_srt",
]
