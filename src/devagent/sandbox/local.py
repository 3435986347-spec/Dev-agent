"""Local 后端：受限子进程 + 临时 HOME。

**能力边界（必须让用户知道）**：
- 能防：路径逃逸、误删工作区外文件、密钥被子进程继承、命令挂死、输出爆炸；
- 不能防：恶意代码主动外连、读取工作区外的可读文件（除非被策略拦下）、
  内存炸弹（macOS 无 cgroup，`RLIMIT_AS` 不可靠）。

所以它叫"受限子进程"，不叫"沙箱隔离"。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import signal
import sys
import tempfile
import time
from pathlib import Path

from devagent.sandbox.base import ExecResult, SandboxError, SandboxInfo
from devagent.sandbox.limits import build_env, make_preexec, truncate_output
from devagent.sandbox.pathguard import resolve_in_workspace
from devagent.sandbox.watchdog import ResourceLimits
from devagent.sandbox.watchdog import start as start_watchdog

_SHELL = shutil.which("bash") or "/bin/sh"
_TERM_GRACE_S = 2.0


class LocalSandbox:
    backend = "local"

    def __init__(
        self,
        workspace: Path,
        *,
        run_id: str = "local",
        temp_root: Path | None = None,
        limits: ResourceLimits | None = None,
        default_timeout_s: float = 120.0,
    ) -> None:
        self._workspace = workspace.resolve()
        self._run_id = run_id
        self._temp_root = temp_root
        self._limits = limits or ResourceLimits.from_env()
        self._default_timeout_s = default_timeout_s
        self._root: Path | None = None
        self._home: Path | None = None
        self._tmp: Path | None = None
        self._started = False

    # ------------------------------------------------------------------ #
    async def start(self) -> None:
        if self._started:
            return
        if self._temp_root is None:
            # 前缀刻意不含空格与中文：本机工作区路径含空格，子进程 HOME 不能跟着脏
            self._root = Path(tempfile.mkdtemp(prefix=f"devagent-{self._run_id}-"))
        else:
            self._root = self._temp_root
            self._root.mkdir(parents=True, exist_ok=True)
        self._home = self._root / "home"
        self._tmp = self._root / "tmp"
        self._home.mkdir(parents=True, exist_ok=True)
        self._tmp.mkdir(parents=True, exist_ok=True)
        self._started = True

    async def stop(self) -> None:
        if self._root is not None and self._root.exists():
            shutil.rmtree(self._root, ignore_errors=True)
        self._started = False
        self._root = None
        self._home = None
        self._tmp = None

    # ------------------------------------------------------------------ #
    def host_path(self, relative: str) -> Path:
        return resolve_in_workspace(self._workspace, relative)

    def info(self) -> SandboxInfo:
        return SandboxInfo(
            backend=self.backend,
            available=True,
            detail=f"local subprocess (python {sys.version.split()[0]}, shell {_SHELL})",
            workspace=str(self._workspace),
            warnings=[
                "无内核级网络隔离：外连靠策略拦截，可被绕过",
                "无文件系统命名空间：靠路径校验，不是强隔离",
                "macOS 无 cgroup：内存上限只能事后发现",
            ],
        )

    @property
    def temp_root(self) -> Path | None:
        return self._root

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
        if not self._started:
            await self.start()
        assert self._home is not None and self._tmp is not None

        try:
            workdir = resolve_in_workspace(self._workspace, cwd)
        except Exception as exc:
            raise SandboxError(f"工作目录非法: {cwd}: {exc}") from exc
        if not workdir.is_dir():
            raise SandboxError(f"工作目录不存在: {cwd}")

        argv = self._build_argv(cmd, network)
        timeout = timeout_s or self._default_timeout_s
        child_env = build_env(home=str(self._home), tmpdir=str(self._tmp), extra=env)

        started = time.perf_counter()
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(workdir),
                env=child_env,
                stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
                preexec_fn=make_preexec(cpu_seconds=int(timeout) + 5),
            )
        except (OSError, ValueError) as exc:
            raise SandboxError(f"无法启动子进程: {exc}") from exc

        timed_out = False
        payload = stdin.encode("utf-8") if stdin is not None else None
        communication = asyncio.create_task(process.communicate(input=payload))
        # 看门狗：macOS 没有 cgroup，只能在采样超限时杀整个进程组
        watchdog_task, watchdog = start_watchdog(
            process, self._limits, on_exceed=lambda: self._signal_group(process, signal.SIGKILL)
        )
        try:
            raw_out, raw_err = await asyncio.wait_for(
                asyncio.shield(communication), timeout=timeout
            )
        except TimeoutError:
            timed_out = True
            self._signal_group(process, signal.SIGTERM)
            try:
                raw_out, raw_err = await asyncio.wait_for(communication, _TERM_GRACE_S)
            except TimeoutError:
                self._signal_group(process, signal.SIGKILL)
                raw_out, raw_err = await communication
        finally:
            watchdog_task.cancel()

        duration_ms = int((time.perf_counter() - started) * 1000)
        stdout, cut_out = truncate_output(raw_out.decode("utf-8", errors="replace"))
        stderr, cut_err = truncate_output(raw_err.decode("utf-8", errors="replace"))

        return ExecResult(
            exit_code=process.returncode if process.returncode is not None else -1,
            stdout=stdout,
            stderr=stderr,
            duration_ms=duration_ms,
            timed_out=timed_out,
            truncated=cut_out or cut_err,
            killed_by=self._kill_reason(timed_out, watchdog),
        )

    @staticmethod
    def _kill_reason(timed_out: bool, watchdog: object) -> str | None:
        if timed_out:
            return "timeout"
        killed = getattr(watchdog, "killed", False)
        reason = getattr(watchdog, "reason", "")
        return f"watchdog:{reason}" if killed else None

    def _build_argv(self, cmd: str | list[str], network: str | None) -> list[str]:
        """把命令包成 argv。子类（如 Seatbelt）在这里插入外层沙箱包装。

        `network` 由调用方给出语义（如 "install" / "off"），Local 后端忽略它——
        它没有网络隔离能力，如实不做。
        """
        del network
        return [_SHELL, "-c", cmd] if isinstance(cmd, str) else list(cmd)

    @staticmethod
    def _signal_group(process: asyncio.subprocess.Process, sig: int) -> None:
        """向整个进程组发信号，避免只杀父进程留下孙进程。"""
        if process.returncode is not None:
            return
        try:
            os.killpg(os.getpgid(process.pid), sig)
        except (ProcessLookupError, PermissionError, OSError):
            with contextlib.suppress(ProcessLookupError):
                process.kill()
