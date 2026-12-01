"""沙箱后端注册表：谁是默认后端、谁被验证过、验证结论从哪来。

一条硬规则：**`verified` 只能由 `scripts/verify_sandbox.py` 在真实运行后写入**。
代码里没有任何"手工置真"的入口，CLI 也没有 `--mark-verified` 之类的开关。
理由很简单：一个能手工置真的"已验证"标记，等于没有验证。

状态落在 `config/sandbox-verified.json`，随仓库提交，所以"哪次提交、什么时候、
哪几项检查通过"永远可追溯。
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

VERIFIED_FILE = Path("config/sandbox-verified.json")

# 从强到弱。默认选"已验证的最强后端"。
BACKEND_ORDER: tuple[str, ...] = ("seatbelt", "docker", "local")

# local 后端的能力边界，写死在代码里，报告与 CLI 都读这里
LOCAL_LIMITS: tuple[str, ...] = (
    "无内核级网络隔离（外连靠策略拦截，可绕过）",
    "无文件系统命名空间（靠路径校验，不是 mount 隔离）",
    "macOS 无 cgroup（内存上限只能事后发现）",
    "无法阻止子进程主动读取工作区外的可读文件（除非命中策略规则）",
)


class BackendRecord(BaseModel):
    name: str
    verified: bool = False
    verified_at: str | None = None
    verified_commit: str | None = None
    # 检查名 -> "pass" / "fail: 原因" / "n/a: 原因"
    checks: dict[str, str] = Field(default_factory=dict)
    detail: str = ""
    # 已知能力缺口（如实写，不粉饰）
    limitations: list[str] = Field(default_factory=list)


def load_records(path: Path = VERIFIED_FILE) -> dict[str, BackendRecord]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    records: dict[str, BackendRecord] = {}
    for name, payload in (raw.get("backends") or {}).items():
        try:
            records[name] = BackendRecord.model_validate({"name": name, **payload})
        except ValueError:
            continue
    return records


def write_record(record: BackendRecord, path: Path = VERIFIED_FILE) -> None:
    """只允许验证脚本调用。其它地方想"置真"是设计上的错误。"""
    records = load_records(path)
    records[record.name] = record
    payload = {
        "note": "此文件由 scripts/verify_sandbox.py 自动写入，请勿手工编辑",
        "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "backends": {
            name: item.model_dump(exclude={"name"}) for name, item in sorted(records.items())
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def git_commit() -> str | None:
    """取当前 commit，写进验证记录。取不到就返回 None（不编造）。"""
    import subprocess

    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def resolve_backend(requested: str | None = None, *, path: Path = VERIFIED_FILE) -> str:
    """决定用哪个后端。

    - 显式指定就用指定的（哪怕没验证过，但调用方要自己承担）；
    - 否则按 BACKEND_ORDER 选第一个 `verified=True` 的；
    - 都没有就落到 local（它需要 DEVAGENT_ALLOW_LOCAL=1 才允许真实运行）。
    """
    if requested:
        return requested
    records = load_records(path)
    for name in BACKEND_ORDER:
        record = records.get(name)
        if record is not None and record.verified:
            return name
    return "local"


def allow_local() -> bool:
    """local 后端是否被显式放行。"""
    return os.environ.get("DEVAGENT_ALLOW_LOCAL", "").strip() in {"1", "true", "yes"}


LOCAL_RISK_NOTICE = """\
拒绝在 local 后端上执行真实任务。

local 后端只做"防手滑"，不防恶意代码：
  · 无内核级网络隔离（外连靠策略拦截，可绕过）
  · 无文件系统命名空间（靠路径校验，不是 mount 隔离）
  · macOS 无 cgroup（内存上限只能事后发现）
  · 阻止不了子进程主动读取工作区外的可读文件

如果你确认要在这种条件下运行（例如跑自己的测试、或本机没有更强后端），显式设置：

    export DEVAGENT_ALLOW_LOCAL=1

生产环境请使用已验证的 seatbelt / 容器后端（`devagent sandbox backends` 查看状态）。
"""


__all__ = [
    "BACKEND_ORDER",
    "LOCAL_LIMITS",
    "LOCAL_RISK_NOTICE",
    "VERIFIED_FILE",
    "BackendRecord",
    "allow_local",
    "git_commit",
    "load_records",
    "resolve_backend",
    "write_record",
]
