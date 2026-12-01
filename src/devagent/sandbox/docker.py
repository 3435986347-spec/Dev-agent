"""Docker 后端：容器隔离。

设计参数（对应 ARCHITECTURE §8.2）：
- `--network none` 默认断网，需要装依赖时显式切换；
- `--read-only` + `--tmpfs /tmp`，容器根文件系统不可写；
- 只把 workspace 以 rw 挂进 `/workspace`；
- `--memory/--cpus/--pids-limit` 限制资源。

**本机没有 Docker，这个后端没有经过实跑验证**（`verified=False`）。
代码路径靠 `probe()` 短路：不可用时直接报清楚原因，而不是等到执行才炸。
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import time
from pathlib import Path

from devagent.sandbox.base import ExecResult, Sandbox, SandboxError, SandboxInfo
from devagent.sandbox.limits import truncate_output
from devagent.sandbox.pathguard import resolve_in_workspace

DEFAULT_IMAGE = "python:3.12-slim"


class DockerSandbox:
    backend = "docker"
    verified = False

    def __init__(
        self,
        workspace: Path,
        *,
        run_id: str = "local",
        image: str = DEFAULT_IMAGE,
        network: str = "none",
        memory: str = "4g",
        cpus: str = "2",
        pids_limit: int = 512,
        name: str | None = None,
    ) -> None:
        self._workspace = workspace.resolve()
        self._image = image
        self._network = network
        self._memory = memory
        self._cpus = cpus
        self._pids = pids_limit
        self._name = name or f"devagent-{run_id}"
        self._started = False
        self._available = False
        self._last_error = ""

    # ------------------------------------------------------------------ #
    @staticmethod
    async def probe(timeout_s: float = 5.0) -> tuple[bool, str]:
        if shutil.which("docker") is None:
            return False, "docker 命令不存在（安装 Docker Desktop 后可用）"
        try:
            process = await asyncio.create_subprocess_exec(
                "docker",
                "info",
                "--format",
                "{{.ServerVersion}}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout_s)
        except (TimeoutError, OSError) as exc:
            return False, f"docker 探测失败: {exc}"
        if process.returncode != 0:
            detail = stderr.decode("utf-8", errors="replace").strip().splitlines()
            return False, f"docker daemon 不可用: {detail[-1] if detail else 'unknown'}"
        return True, f"docker {stdout.decode().strip()}"

    def info(self) -> SandboxInfo:
        detail = self._last_error or ("已启动" if self._started else "未探测")
        return SandboxInfo(
            backend=self.backend,
            available=self._available,
            detail=detail,
            workspace=str(self._workspace),
            warnings=[
                "本后端未经实跑验证（本机无 Docker）",
                f"镜像 {self._image}，网络 {self._network}",
            ],
        )

    def host_path(self, relative: str) -> Path:
        return resolve_in_workspace(self._workspace, relative)

    @property
    def name(self) -> str:
        return self._name

    # ------------------------------------------------------------------ #
    async def _docker(self, *args: str, timeout_s: float = 60.0) -> ExecResult:
        started = time.perf_counter()
        try:
            process = await asyncio.create_subprocess_exec(
                "docker",
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout_s)
        except TimeoutError as exc:
            raise SandboxError(f"docker 命令超时: {' '.join(args[:3])}") from exc
        except OSError as exc:
            raise SandboxError(f"docker 调用失败: {exc}") from exc

        out, cut_out = truncate_output(stdout.decode("utf-8", errors="replace"))
        err, cut_err = truncate_output(stderr.decode("utf-8", errors="replace"))
        return ExecResult(
            exit_code=process.returncode or 0,
            stdout=out,
            stderr=err,
            duration_ms=int((time.perf_counter() - started) * 1000),
            truncated=cut_out or cut_err,
        )

    async def start(self) -> None:
        if self._started:
            return
        available, detail = await self.probe()
        self._available = available
        if not available:
            self._last_error = detail
            raise SandboxError(detail)

        args = [
            "run",
            "-d",
            "--rm",
            "--name",
            self._name,
            "--network",
            self._network,
            "--memory",
            self._memory,
            "--cpus",
            self._cpus,
            "--pids-limit",
            str(self._pids),
            "--read-only",
            "--tmpfs",
            "/tmp:rw,size=1g",  # noqa: S108 - 容器内 tmpfs，不是宿主临时目录
            "-e",
            "HOME=/tmp/home",
            "-v",
            f"{self._workspace}:/workspace:rw",
            "-w",
            "/workspace",
            self._image,
            "sleep",
            "infinity",
        ]
        result = await self._docker(*args, timeout_s=300.0)
        if result.exit_code != 0:
            self._last_error = result.stderr.strip()[-300:]
            raise SandboxError(f"容器启动失败: {self._last_error}")
        self._started = True

    async def stop(self) -> None:
        if not self._started:
            return
        await self._docker("rm", "-f", self._name, timeout_s=30.0)
        self._started = False

    # ------------------------------------------------------------------ #
    async def exec(
        self,
        cmd: str | list[str],
        *,
        cwd: str = ".",
        timeout_s: float = 120.0,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        network: str | None = None,
    ) -> ExecResult:
        if not self._started:
            await self.start()

        try:
            resolve_in_workspace(self._workspace, cwd)
        except Exception as exc:
            raise SandboxError(f"工作目录非法: {cwd}: {exc}") from exc

        workdir = f"/workspace/{cwd.lstrip('./')}".rstrip("/") or "/workspace"
        script = cmd if isinstance(cmd, str) else " ".join(cmd)
        args = ["exec", "-w", workdir]
        for key, value in (env or {}).items():
            args += ["-e", f"{key}={value}"]
        args += [self._name, "sh", "-c", script]

        started = time.perf_counter()
        process: asyncio.subprocess.Process | None = None
        try:
            process = await asyncio.create_subprocess_exec(
                "docker",
                *args,
                stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            payload = stdin.encode("utf-8") if stdin is not None else None
            stdout, stderr = await asyncio.wait_for(
                process.communicate(input=payload), timeout_s
            )
            timed_out = False
        except TimeoutError:
            timed_out = True
            await self._docker("exec", self._name, "pkill", "-f", script[:60])
            stdout = b""
            stderr = "超时：容器内进程可能仍在运行，已尝试 pkill".encode()
            if process is not None and process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
        except OSError as exc:
            raise SandboxError(f"docker exec 失败: {exc}") from exc

        out, cut_out = truncate_output(stdout.decode("utf-8", errors="replace"))
        err, cut_err = truncate_output(stderr.decode("utf-8", errors="replace"))
        return ExecResult(
            exit_code=process.returncode if process and process.returncode is not None else -1,
            stdout=out,
            stderr=err,
            duration_ms=int((time.perf_counter() - started) * 1000),
            timed_out=timed_out,
            truncated=cut_out or cut_err,
            killed_by="timeout" if timed_out else None,
        )


async def build_sandbox(
    workspace: Path,
    *,
    run_id: str,
    prefer: str = "auto",
) -> tuple[Sandbox, SandboxInfo]:
    """按偏好选择后端。`auto` 时有 Docker 用 Docker，否则回落 Local。"""
    from devagent.sandbox.local import LocalSandbox

    if prefer in {"auto", "docker"}:
        available, detail = await DockerSandbox.probe()
        if available:
            sandbox = DockerSandbox(workspace, run_id=run_id)
            return sandbox, SandboxInfo(
                backend="docker", available=True, detail=detail, workspace=str(workspace)
            )
        if prefer == "docker":
            raise SandboxError(detail)

    local = LocalSandbox(workspace, run_id=run_id)
    await local.start()
    info = local.info()
    if prefer == "auto":
        info.detail += "（未检测到可用 Docker，已回落 Local）"
    return local, info
