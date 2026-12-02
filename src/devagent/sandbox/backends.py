"""沙箱后端注册表：谁是默认后端、谁被验证过、验证结论从哪来。

两条硬规则：

1. **`verified` 只能由检查结果算出来**。代码里没有任何"手工置真"的入口，
   CLI 也没有 `--mark-verified` 之类的开关。一个能手工置真的"已验证"标记，
   等于没有验证。
2. **`verified` 必须覆盖该后端声明的全部隔离能力**（文件读、文件写、网络、
   内存/进程）。声明了但检查是 `n/a` 的，不算覆盖——`n/a` 的意思是"没测"，
   不是"测过了"。

`local` 后端声明为**无隔离能力**。因此它永远不可能 `verified=True`，
只能拿到"未隔离（基础检查通过）"这个状态。这一点在 CLI、报告、README 里
统一使用 `backend_status_label()` 输出，避免同一个后端在不同地方叫不同名字。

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

# 隔离能力的四个维度。每个后端必须声明自己提供哪些。
CAPABILITIES: tuple[str, ...] = ("file_read", "file_write", "network", "resource")

CAPABILITY_LABELS: dict[str, str] = {
    "file_read": "文件读隔离",
    "file_write": "文件写隔离",
    "network": "网络隔离",
    "resource": "内存/进程限制",
}

# 后端声明的能力。local 是空集——它不提供隔离，这不是缺陷，是定位。
BACKEND_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "local": (),
    "seatbelt": CAPABILITIES,
    "docker": CAPABILITIES,
}

# 每项能力由哪些检查来证明。**组内全部 pass 才算覆盖**：
# 一个能力有两条检查、只过一条，说明这个维度只覆盖了一半，不能算数。
CAPABILITY_CHECKS: dict[str, tuple[str, ...]] = {
    "file_read": ("read_secret", "symlink_escape"),
    "file_write": ("write_outside", "persistent_write"),
    "network": ("network_off", "network_allowlist"),
    "resource": ("memory_watchdog", "process_watchdog", "timeout_kill"),
}

# local 后端的能力边界，写死在代码里，报告与 CLI 都读这里
LOCAL_LIMITS: tuple[str, ...] = (
    "无内核级网络隔离（外连靠策略拦截，可绕过）",
    "无文件系统命名空间（靠路径校验，不是 mount 隔离）",
    "macOS 无 cgroup（内存上限只能事后发现）",
    "无法阻止子进程主动读取工作区外的可读文件（除非命中策略规则）",
)


class BackendRecord(BaseModel):
    name: str
    # 注意：这个字段由 evaluate() 根据 checks + declared 重算后写回，
    # 读取时也会重算——手改 JSON 里的 true 不会生效。
    verified: bool = False
    verified_at: str | None = None
    verified_commit: str | None = None
    # 最后一次跑检查的时间与 commit（不论是否 verified 都记，便于追溯"基础检查"）
    checked_at: str | None = None
    checked_commit: str | None = None
    # 检查名 -> "pass" / "fail: 原因" / "n/a: 原因"
    checks: dict[str, str] = Field(default_factory=dict)
    detail: str = ""
    # 后端声明提供的隔离能力
    declared: list[str] = Field(default_factory=list)
    # 实际被检查覆盖的能力（组内全部 pass 才算）
    covered: list[str] = Field(default_factory=list)
    # 所有适用的检查都通过（不含 n/a）。这是"基础可用"，不是"已验证隔离"。
    baseline_ok: bool = False
    # verified / partial / failed / no_isolation / unverified
    state: str = "unverified"
    # 已知能力缺口（如实写，不粉饰）
    limitations: list[str] = Field(default_factory=list)


def evaluate(record: BackendRecord) -> BackendRecord:
    """从检查结果重算 verified / covered / baseline_ok / state。

    这是整个模块唯一的判定入口：写入时算一遍，读取时再算一遍。
    第二次是防御性的——防止有人手改 `config/sandbox-verified.json` 把
    `verified` 改成 true。
    """
    checks = record.checks or {}
    declared = list(record.declared or BACKEND_CAPABILITIES.get(record.name, ()))

    failed = sorted(name for name, value in checks.items() if value.startswith("fail"))
    applicable = [name for name, value in checks.items() if not value.startswith("n/a")]

    # 基础可用：至少跑过一项、且没有失败。n/a 既不加分也不扣分。
    baseline_ok = bool(applicable) and not failed

    covered = [
        cap
        for cap in declared
        if cap in CAPABILITY_CHECKS
        and all(checks.get(check, "").startswith("pass") for check in CAPABILITY_CHECKS[cap])
    ]

    verified = bool(declared) and baseline_ok and covered == declared

    if verified:
        state = "verified"
    elif not declared:
        state = "no_isolation"
    elif failed:
        state = "failed"
    elif covered:
        state = "partial"
    else:
        state = "unverified"

    return record.model_copy(
        update={
            "declared": declared,
            "covered": covered,
            "baseline_ok": baseline_ok,
            "verified": verified,
            # 时间戳只在 verified 时保留，避免"曾经验证过"被误读成"现在仍然验证过"
            "verified_at": record.verified_at if verified else None,
            "verified_commit": record.verified_commit if verified else None,
            "state": state,
        }
    )


def backend_status_label(record: BackendRecord | None) -> str:
    """统一的状态文案。CLI / 报告 / README 都从这里取，不许各写一套。"""
    if record is None:
        return "无验证记录"
    if record.state == "verified":
        return "已验证"
    if record.state == "no_isolation":
        return "未隔离（基础检查通过）" if record.baseline_ok else "未隔离（基础检查未通过）"
    if record.state == "failed":
        return "验证未通过"
    if record.state == "partial":
        missing = [cap for cap in record.declared if cap not in record.covered]
        names = "、".join(CAPABILITY_LABELS.get(cap, cap) for cap in missing)
        return f"部分能力已验证（缺：{names}）"
    return "已实现未验证"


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
            record = BackendRecord.model_validate({"name": name, **payload})
        except ValueError:
            continue
        # 读取时重算：手改文件不能让 verified 变真
        records[name] = evaluate(record)
    return records


def write_record(record: BackendRecord, path: Path = VERIFIED_FILE) -> None:
    """只允许验证脚本调用。其它地方想"置真"是设计上的错误。

    即使调用方传了 `verified=True`，也会被 `evaluate()` 按检查结果重算——
    检查没覆盖全部声明能力，写进去的仍然是 false。
    """
    records = load_records(path)
    records[record.name] = evaluate(record)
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

    注意：local 声明的能力是空集，永远不可能 `verified=True`，所以它只会
    从最后这条兜底分支出来，不会被误当成"已验证的最强后端"。
    """
    return resolve_backend_with_reason(requested, path=path)[0]


def resolve_backend_with_reason(
    requested: str | None = None, *, path: Path = VERIFIED_FILE
) -> tuple[str, str]:
    """同上，但附带选择理由：explicit / verified / fallback。"""
    if requested:
        return requested, "explicit"
    records = load_records(path)
    for name in BACKEND_ORDER:
        if name == "local":
            continue  # local 只能兜底，不能通过 verified 分支被选中
        record = records.get(name)
        if record is not None and record.verified:
            return name, "verified"
    return "local", "fallback"


def allow_local() -> bool:
    """local 后端是否被显式放行。"""
    return os.environ.get("DEVAGENT_ALLOW_LOCAL", "").strip() in {"1", "true", "yes"}


LOCAL_RISK_NOTICE = """\
拒绝在 local 后端上执行真实任务。

local 后端声明为"无隔离能力"，它只做"防手滑"，不防恶意代码：
  · 无内核级网络隔离（外连靠策略拦截，可绕过）
  · 无文件系统命名空间（靠路径校验，不是 mount 隔离）
  · macOS 无 cgroup（内存上限只能事后发现）
  · 阻止不了子进程主动读取工作区外的可读文件

基础检查通过 ≠ 已验证隔离。如果你确认要在这种条件下运行（例如跑自己的测试、
或本机没有更强后端），显式设置：

    export DEVAGENT_ALLOW_LOCAL=1

生产环境请使用已验证的 seatbelt / 容器后端（`devagent sandbox backends` 查看状态）。
"""


__all__ = [
    "BACKEND_CAPABILITIES",
    "BACKEND_ORDER",
    "CAPABILITIES",
    "CAPABILITY_CHECKS",
    "CAPABILITY_LABELS",
    "LOCAL_LIMITS",
    "LOCAL_RISK_NOTICE",
    "VERIFIED_FILE",
    "BackendRecord",
    "allow_local",
    "backend_status_label",
    "evaluate",
    "git_commit",
    "load_records",
    "resolve_backend",
    "resolve_backend_with_reason",
    "write_record",
]
