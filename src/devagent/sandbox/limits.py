"""资源限制与输出裁剪。

在 Local 后端上，真正能兜底的只有三样：**墙钟超时 + 进程组 kill + 输出上限**。
rlimit 是尽力而为：
- macOS 的 `RLIMIT_AS`（虚拟内存）基本不生效，不依赖它；
- `RLIMIT_NPROC` 在 macOS 上是**按用户**计数的，设了会影响整个登录会话，坚决不设；
- `RLIMIT_CPU` 与 `RLIMIT_FSIZE` 可用，作为超时之外的补充。

这些限制的边界写在 README 的「安全模型」里，不假装是强隔离。
"""

from __future__ import annotations

import contextlib
import os
import re
import resource
from collections.abc import Callable

HEAD_BYTES = 8_000
TAIL_BYTES = 4_000
MAX_OUTPUT_BYTES = HEAD_BYTES + TAIL_BYTES

# 只透传这些变量给子进程；其余（尤其是密钥）一律不带
ENV_ALLOWLIST: tuple[str, ...] = (
    "PATH",
    "LANG",
    "LC_ALL",
    "TERM",
    "TZ",
    "PYTHONIOENCODING",
    "SHELL",
)

# 名字里带这些词的变量，即使是显式传入也拒绝
SENSITIVE_ENV = re.compile(
    r"(?i)(api[_-]?key|access[_-]?key|secret|token|password|passwd|credential|session|cookie|auth)"
)


def truncate_output(
    text: str, *, head: int = HEAD_BYTES, tail: int = TAIL_BYTES
) -> tuple[str, bool]:
    """保留头部与尾部，中间用标记代替。

    为什么留尾部：报错几乎总在最后几行。只截头会把最有用的信息丢掉。
    """
    if len(text) <= head + tail:
        return text, False
    omitted = len(text) - head - tail
    return f"{text[:head]}\n…（已省略 {omitted} 字符）…\n{text[-tail:]}", True


def build_env(
    *,
    home: str,
    tmpdir: str,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """构造子进程环境：白名单 + 强制覆盖 HOME/TMPDIR。"""
    env: dict[str, str] = {}
    for key in ENV_ALLOWLIST:
        value = os.environ.get(key)
        if value:
            env[key] = value
    env["HOME"] = home
    env["TMPDIR"] = tmpdir
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    for key, value in (extra or {}).items():
        if SENSITIVE_ENV.search(key):
            continue
        env[key] = value
    return env


def make_preexec(*, cpu_seconds: int, max_file_mb: int = 200) -> Callable[[], None] | None:
    """返回设置 rlimit 的 preexec 回调。

    注意：`preexec_fn` 在多线程父进程里有死锁风险（Python 文档明确警告）。
    这里只做三次 setrlimit，不分配内存、不加锁，风险可控；进程组用
    `start_new_session=True` 处理，不放进 preexec。
    """

    def _apply() -> None:
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
        with contextlib.suppress(ValueError, OSError):
            limit = max_file_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(resource.RLIMIT_NOFILE, (1024, 1024))

    if os.name != "posix":
        return None
    return _apply
