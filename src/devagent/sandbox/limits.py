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
import sys
from collections.abc import Callable
from pathlib import Path

HEAD_BYTES = 8_000
TAIL_BYTES = 4_000
MAX_OUTPUT_BYTES = HEAD_BYTES + TAIL_BYTES

# 只透传这些变量给子进程；其余（尤其是密钥）一律不带。
# 后面几个是**工具链位置**：SDK 装在用户目录，而沙箱会把 HOME 换成临时目录，
# 不透传的话 rustup 找不到 ~/.rustup（报 "no default toolchain"）、dotnet 找不到 SDK。
# 代价是依赖缓存与宿主共享，但工作区仍然是隔离的。
ENV_ALLOWLIST: tuple[str, ...] = (
    "PATH",
    "LANG",
    "LC_ALL",
    "TERM",
    "TZ",
    "PYTHONIOENCODING",
    "SHELL",
    "RUSTUP_HOME",
    "CARGO_HOME",
    "DOTNET_ROOT",
    "GOPATH",
    "GOROOT",
    "JAVA_HOME",
)

# 工具链可能装在用户目录，而启动 agent 的 shell 未必把它们的 bin 放进 PATH
# （WorkBuddy 的 shell 运行时会重写 PATH）。这里补上已知位置：
# 找不到 go/cargo/dotnet 会让整个语言的评测被 skip，而这与本机是否装了 SDK 无关。
TOOLCHAIN_BIN_DIRS: tuple[str, ...] = (
    "~/.local/go/bin",
    "~/.cargo/bin",
    "~/.dotnet",
    "~/.local/bin",
    "/opt/homebrew/bin",
    "/usr/local/bin",
)


# 这些变量指向"SDK 装在哪"。父进程没设时按常见位置补默认值——
# 不补的话，隔离 HOME 会让 rustup 报 "no default toolchain"、dotnet 找不到 SDK。
DEFAULT_TOOLCHAIN_ENV: dict[str, str] = {
    "RUSTUP_HOME": "~/.rustup",
    "CARGO_HOME": "~/.cargo",
    "DOTNET_ROOT": "~/.dotnet",
    "GOROOT": "~/.local/go",
    "GOPATH": "~/go",
}


def toolchain_path(base: str | None = None) -> str:
    """在给定 PATH 后面补上已知工具链目录（只补真实存在的）。"""
    raw_path = base if base is not None else os.environ.get("PATH", "")
    parts = [item for item in raw_path.split(":") if item]
    for raw in TOOLCHAIN_BIN_DIRS:
        resolved = str(Path(raw).expanduser())
        if resolved not in parts and Path(resolved).is_dir():
            parts.append(resolved)
    return ":".join(parts)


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


def strip_agent_venv(path: str) -> str:
    """把 agent 自己的虚拟环境从 PATH 里剔除。

    为什么必须这么做：DevAgent 自己通常跑在 `uv run` 下，PATH 里带着本仓库的
    `.venv/bin`。如果原样传给子进程，生成项目里的 `uv run pytest` 会**借用**
    我们仓库装好的 pytest —— 项目自己没装依赖也能"测试通过"，这是假阳性。
    """
    prefix = Path(sys.prefix).resolve()
    kept: list[str] = []
    for entry in path.split(os.pathsep):
        if not entry:
            continue
        try:
            if Path(entry).resolve().is_relative_to(prefix):
                continue
        except OSError:
            pass
        kept.append(entry)
    return os.pathsep.join(kept)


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
        if not value:
            continue
        env[key] = strip_agent_venv(value) if key == "PATH" else value
    for key, raw in DEFAULT_TOOLCHAIN_ENV.items():
        if env.get(key):
            continue
        resolved = str(Path(raw).expanduser())
        if Path(resolved).is_dir():
            env[key] = resolved
    env["PATH"] = toolchain_path(env.get("PATH"))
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
