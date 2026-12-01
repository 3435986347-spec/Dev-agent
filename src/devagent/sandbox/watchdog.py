"""资源看门狗：macOS 没有 cgroup，只能"周期采样 + 超限杀进程组"。

这是**尽力限制，不是硬隔离**。如实写在 README 与报告里：

- 采样有间隔（默认 400ms），峰值可能短暂超过阈值；
- 只能在事后发现，不能阻止进程在采样间隔内把内存吃满；
- 进程数按**进程组**统计，逃到别的进程组的子进程统计不到（所以还要靠 kill 整个进程组）。

为什么不设 `RLIMIT_AS`：macOS 上它对 mmap 分配基本无效，设了会给人虚假的安全感。
为什么不设 `RLIMIT_NPROC`：macOS 按**用户**计数，设了会影响整个登录会话。
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from dataclasses import dataclass

import structlog

log = structlog.get_logger(__name__)

SAMPLE_INTERVAL_S = 0.4


@dataclass(frozen=True)
class ResourceLimits:
    max_memory_mb: int = 2048
    max_processes: int = 300

    @classmethod
    def from_env(cls) -> ResourceLimits:
        def _int(name: str, default: int) -> int:
            raw = os.environ.get(name, "").strip()
            return int(raw) if raw.isdigit() else default

        return cls(
            max_memory_mb=_int("DEVAGENT_MAX_MEMORY_MB", 2048),
            max_processes=_int("DEVAGENT_MAX_PROCESSES", 300),
        )


@dataclass
class WatchdogResult:
    killed: bool = False
    reason: str = ""
    peak_memory_mb: int = 0
    peak_processes: int = 0


def _psutil() -> object | None:
    try:
        import psutil  # type: ignore[import-untyped]
    except ImportError:
        return None
    return psutil


def available() -> tuple[bool, str]:
    """看门狗是否真的能采样。不能采样就必须说出来，不能静默不限制。"""
    psutil = _psutil()
    if psutil is None:
        return False, "psutil 未安装，无法采样内存与进程数（看门狗不可用）"
    try:
        psutil.Process().memory_info()  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001
        return False, f"无法读取自身内存信息: {exc}"
    return True, "psutil 可用"


def sample_group(pgid: int) -> tuple[int, int]:
    """返回 (进程组总 RSS MB, 进程数)。

    为什么用 psutil 而不是 `ps`：`ps` 在受限环境里会被拒绝（本机实测
    `operation not permitted: ps`），而且它是外部命令，多一层可被绕过的依赖。
    psutil 走 libproc 系统调用。`os.getpgid` 用来判断进程是否属于目标进程组
    ——psutil 没有直接的 pgid 接口。
    """
    psutil = _psutil()
    if psutil is None:
        return 0, 0
    total_bytes = 0
    count = 0
    for proc in psutil.process_iter(["pid"]):  # type: ignore[attr-defined]
        try:
            if os.getpgid(proc.pid) != pgid:
                continue
            total_bytes += proc.memory_info().rss
        except Exception:  # noqa: BLE001, S112 - 进程随时可能退出，跳过即可
            continue
        count += 1
    return total_bytes // (1024 * 1024), count


async def watch(
    process: asyncio.subprocess.Process,
    limits: ResourceLimits,
    *,
    on_exceed: Callable[[], None],
    result: WatchdogResult | None = None,
) -> WatchdogResult:
    """周期采样进程组；超限时调用 `on_exceed()`（杀整个进程组）并返回原因。"""
    outcome = result if result is not None else WatchdogResult()
    if process.returncode is not None:
        return outcome
    try:
        pgid = os.getpgid(process.pid)
    except (ProcessLookupError, OSError):
        return outcome

    while process.returncode is None:
        await asyncio.sleep(SAMPLE_INTERVAL_S)
        memory_mb, processes = sample_group(pgid)
        outcome.peak_memory_mb = max(outcome.peak_memory_mb, memory_mb)
        outcome.peak_processes = max(outcome.peak_processes, processes)

        if memory_mb > limits.max_memory_mb:
            outcome.killed = True
            outcome.reason = f"memory {memory_mb}MB > {limits.max_memory_mb}MB"
        elif processes > limits.max_processes:
            outcome.killed = True
            outcome.reason = f"processes {processes} > {limits.max_processes}"

        if outcome.killed:
            log.warning("watchdog_kill", reason=outcome.reason, pid=process.pid)
            on_exceed()
            return outcome
    return outcome


def start(
    process: asyncio.subprocess.Process,
    limits: ResourceLimits,
    *,
    on_exceed: Callable[[], None],
) -> tuple[asyncio.Task[WatchdogResult], WatchdogResult]:
    """启动看门狗。返回 (task, result)；result 会被原地更新，调用方不必等 task。"""
    outcome = WatchdogResult()
    task = asyncio.create_task(
        watch(process, limits, on_exceed=on_exceed, result=outcome)
    )
    return task, outcome


__all__ = [
    "SAMPLE_INTERVAL_S",
    "ResourceLimits",
    "WatchdogResult",
    "sample_group",
    "start",
    "watch",
]
