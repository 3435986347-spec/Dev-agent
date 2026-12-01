"""密钥与配置的加载：**不要求**把密钥放在项目目录里。

为什么单独做一层：
1. `.env` 放在项目目录，等于把明文密钥放进 agent 的工作区——它读得到，也可能
   在生成代码/日志时把它带出去。推荐位置是 `~/.config/devagent/env`（工作区之外）。
2. 文件权限必须收紧到 0600。同机其他用户可读的密钥等于泄漏，要在加载时就警告，
   而不是等出事。

优先级（后者覆盖前者）：进程环境变量 > 配置文件。这样 CI 里直接 export 也能用。
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import structlog

log = structlog.get_logger(__name__)

DEFAULT_ENV_PATH = Path("~/.config/devagent/env")
# 0600 = 仅属主可读写。任何 group/other 位都算过宽。
_MAX_SAFE_MODE = 0o600


class SecretFileError(RuntimeError):
    """配置文件存在但不可用（权限过宽且被要求严格、格式非法等）。"""


def _parse_env_file(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key = key.strip()
        value = value.strip().strip("'\"")
        if key:
            values[key] = value
    return values


def check_permissions(path: Path) -> tuple[bool, str]:
    """检查文件权限是否不宽于 0600。返回 (是否安全, 说明)。"""
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError as exc:
        return False, f"无法读取文件属性: {exc}"
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        return False, f"权限过宽：{oct(mode)}（应为 0600 或更严）"
    return True, f"权限 {oct(mode)}"


def load_env_file(
    path: Path | None = None, *, strict: bool = False, warn: bool = True
) -> dict[str, str]:
    """读取配置文件。默认不存在就返回空，不报错。

    `strict=True` 时，权限过宽会抛异常（供 `devagent doctor` 这类显式检查使用）。
    默认只记一条警告——不能让"权限不对"把一次正常的运行直接打断。
    """
    target = (path or DEFAULT_ENV_PATH).expanduser()
    if not target.is_file():
        return {}

    safe, detail = check_permissions(target)
    if not safe:
        message = f"{target} {detail}"
        if strict:
            raise SecretFileError(message)
        if warn:
            log.warning("env_file_permissions_too_open", path=str(target), detail=detail)

    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        if strict:
            raise SecretFileError(f"无法读取 {target}: {exc}") from exc
        log.warning("env_file_unreadable", path=str(target), error=str(exc))
        return {}
    return _parse_env_file(text)


def apply_env_file(
    path: Path | None = None, *, strict: bool = False, warn: bool = True
) -> list[str]:
    """把配置文件里的变量写进 `os.environ`（已存在的环境变量优先，不覆盖）。

    返回真正被设置的变量名，便于报告"这些配置从哪来"。
    """
    values = load_env_file(path, strict=strict, warn=warn)
    applied: list[str] = []
    for key, value in values.items():
        if key in os.environ:
            continue
        os.environ[key] = value
        applied.append(key)
    if applied:
        log.info("env_file_loaded", path=str((path or DEFAULT_ENV_PATH).expanduser()), keys=applied)
    return applied


__all__ = [
    "DEFAULT_ENV_PATH",
    "SecretFileError",
    "apply_env_file",
    "check_permissions",
    "load_env_file",
]
