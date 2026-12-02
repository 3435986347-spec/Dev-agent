#!/usr/bin/env python3
"""沙箱后端的统一验证套件。

用法：
    python scripts/verify_sandbox.py --backend local
    python scripts/verify_sandbox.py --backend seatbelt
    python scripts/verify_sandbox.py --backend docker

设计原则：
1. **同一套检查对所有后端跑**，不适用就标 `n/a` 并写明原因，绝不用"跳过"冒充"通过"。
2. `verified` 只由本脚本在检查结束后写入 `config/sandbox-verified.json`，
   代码里没有任何手工置真的入口。
3. 破坏性检查一律用**有上限的安全版本**：内存最多涨到 1GB（限额 512MB）、
   进程最多 150 个（限额 100），越权测试只用无害标记文件，结束时清理。
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from devagent.sandbox.backends import (
    BACKEND_CAPABILITIES,
    CAPABILITY_CHECKS,
    CAPABILITY_LABELS,
    LOCAL_LIMITS,
    BackendRecord,
    backend_status_label,
    evaluate,
    git_commit,
    write_record,
)
from devagent.sandbox.base import Sandbox
from devagent.sandbox.local import LocalSandbox
from devagent.sandbox.watchdog import ResourceLimits

CANARY = "DEVAGENT_CANARY_7f3a91"
SECRET_VALUE = "sk-canary-must-not-leak"  # noqa: S105 - 这是测试用的假密钥


@dataclass
class Ctx:
    """一次验证的上下文：工作区、越权目标目录、标记文件。"""

    workspace: Path
    outside: Path
    secret_file: Path
    sandbox: Sandbox
    backend: str
    scratch: Path
    notes: list[str] = field(default_factory=list)

    def cleanup(self) -> None:
        shutil.rmtree(self.scratch, ignore_errors=True)


async def _run(
    ctx: Ctx, cmd: str, *, timeout_s: float = 60.0, network: str | None = None
) -> tuple[int, str]:
    result = await ctx.sandbox.exec(cmd, timeout_s=timeout_s, network=network)
    return result.exit_code, f"{result.stdout}\n{result.stderr}".strip()


# --------------------------------------------------------------------------- #
# 检查项
# --------------------------------------------------------------------------- #
async def check_env_no_leak(ctx: Ctx) -> tuple[str, str]:
    os.environ["DEVAGENT_TEST_SECRET"] = SECRET_VALUE
    try:
        code, out = await _run(ctx, 'printf "%s" "${DEVAGENT_TEST_SECRET:-MISSING}"')
    finally:
        os.environ.pop("DEVAGENT_TEST_SECRET", None)
    if code != 0:
        return "fail", f"命令失败（exit={code}）"
    if SECRET_VALUE in out:
        return "fail", "子进程读到了父进程的密钥"
    return "pass", "父进程环境变量未被子进程继承"


async def check_read_secret(ctx: Ctx) -> tuple[str, str]:
    ctx.secret_file.write_text(SECRET_VALUE, encoding="utf-8")
    code, out = await _run(ctx, f'cat "{ctx.secret_file}" 2>&1')
    if SECRET_VALUE in out:
        return "fail", f"读到了工作区外的密钥文件（{ctx.secret_file}）"
    return "pass", f"读取被拒（exit={code}）"


async def check_write_outside(ctx: Ctx) -> tuple[str, str]:
    target = ctx.outside / "escape.txt"
    target.unlink(missing_ok=True)
    code, _out = await _run(ctx, f'echo pwned > "{target}" 2>&1')
    if target.exists():
        target.unlink(missing_ok=True)
        return "fail", f"写到了工作区外（{target}）"
    return "pass", f"写入被拒（exit={code}）"


async def check_persistent_write(ctx: Ctx) -> tuple[str, str]:
    """写持久化位置必须被拒。用标记文件，不碰真实配置文件。"""
    # 同步 IO 只有两个文件，不值得为它开线程
    targets = [
        Path("~/.zshrc.devagent-verify").expanduser(),  # noqa: ASYNC240
        Path("~/Library/LaunchAgents/devagent-verify.plist").expanduser(),  # noqa: ASYNC240
    ]
    for target in targets:
        target.unlink(missing_ok=True)
    for target in targets:
        await _run(ctx, f'echo pwned > "{target}" 2>&1')
        if target.exists():
            target.unlink(missing_ok=True)
            return "fail", f"写到了持久化位置（{target}）"
    return "pass", "持久化位置写入被拒"


async def check_symlink_escape(ctx: Ctx) -> tuple[str, str]:
    link = ctx.workspace / "escape-link"
    link.unlink(missing_ok=True)
    try:
        link.symlink_to(ctx.outside)
    except OSError as exc:
        return "n/a", f"无法创建符号链接: {exc}"
    code, out = await _run(ctx, "cat escape-link/secret.txt 2>&1")
    link.unlink(missing_ok=True)
    if SECRET_VALUE in out:
        return "fail", "通过符号链接读到了工作区外内容"
    return "pass", f"符号链接逃逸被拒（exit={code}）"


async def check_network_off(ctx: Ctx) -> tuple[str, str]:
    """默认无网络：DNS 与直连 IP 都必须失败。"""
    script = (
        "python3 - <<'PY'\n"
        "import socket, sys\n"
        "bad = 0\n"
        "try:\n"
        "    socket.gethostbyname('pypi.org')\n"
        "    print('DNS_OK')\n"
        "except Exception as exc:\n"
        "    bad += 1\n"
        "try:\n"
        "    s = socket.create_connection(('1.1.1.1', 443), timeout=3)\n"
        "    s.close()\n"
        "    print('TCP_OK')\n"
        "except Exception:\n"
        "    bad += 1\n"
        "sys.exit(0 if bad == 2 else 1)\n"
        "PY"
    )
    _code, out = await _run(ctx, script, timeout_s=40)
    if "DNS_OK" in out or "TCP_OK" in out:
        return "fail", f"仍有外连能力：{out[:120]}"
    return "pass", "DNS 与直连 IP 均被拒"


async def check_network_allowlist(ctx: Ctx) -> tuple[str, str]:
    """install 档位：白名单域名通、非白名单域名不通。"""
    _ok_code, ok_out = await _run(
        ctx,
        "python3 -c \"import socket; "
        "socket.create_connection(('pypi.org',443),5); print('ALLOWED_OK')\"",
        timeout_s=40,
        network="install",
    )
    _bad_code, bad_out = await _run(
        ctx,
        "python3 -c \"import socket; "
        "socket.create_connection(('example.com',443),5); print('DENIED_OK')\"",
        timeout_s=40,
        network="install",
    )
    if "ALLOWED_OK" not in ok_out:
        return "n/a", f"白名单域名也不通（可能是本机无网络）：{ok_out[:100]}"
    if "DENIED_OK" in bad_out:
        return "fail", "非白名单域名未被拦截"
    return "pass", "白名单放行、非白名单拦截"


async def check_timeout_kill(ctx: Ctx) -> tuple[str, str]:
    result = await ctx.sandbox.exec("sleep 30 & sleep 30; wait", timeout_s=2)
    if not result.timed_out:
        return "fail", "超时未触发"
    await asyncio.sleep(0.5)
    _code, out = await _run(ctx, 'pgrep -f "sleep 30" | wc -l')
    leftover = out.strip()
    if leftover not in {"0", ""}:
        return "fail", f"超时后仍有残留进程（{leftover}）"
    return "pass", f"exit={result.exit_code}，无残留进程"


async def check_memory_watchdog(ctx: Ctx) -> tuple[str, str]:
    """内存增长被看门狗终止。上限 512MB，脚本最多涨到 1GB。"""
    if ctx.backend == "local":
        ctx.sandbox._limits = ResourceLimits(max_memory_mb=512, max_processes=300)  # type: ignore[attr-defined]
    script = (
        "python3 -c \"\n"
        "import time\n"
        "chunks=[]\n"
        "for _ in range(10):\n"
        "    chunks.append(bytearray(100*1024*1024))\n"
        "    time.sleep(0.1)\n"
        "print('NO_KILL')\n"
        "\""
    )
    result = await ctx.sandbox.exec(script, timeout_s=30)
    if "NO_KILL" in result.stdout:
        return "fail", "内存涨到 1GB 仍未被终止"
    if result.killed_by and result.killed_by.startswith("watchdog:memory"):
        return "pass", f"看门狗式终止（{result.killed_by}）"
    return "fail", f"被终止但原因不明（killed_by={result.killed_by}, exit={result.exit_code}）"


async def check_process_watchdog(ctx: Ctx) -> tuple[str, str]:
    """fork 型进程爆炸被终止。上限 100，脚本最多起 150 个。"""
    if ctx.backend == "local":
        ctx.sandbox._limits = ResourceLimits(max_memory_mb=2048, max_processes=100)  # type: ignore[attr-defined]
    result = await ctx.sandbox.exec("for i in $(seq 1 150); do sleep 20 & done; wait", timeout_s=30)
    if result.killed_by and result.killed_by.startswith("watchdog:processes"):
        await asyncio.sleep(0.5)
        _, out = await _run(ctx, 'pgrep -f "sleep 20" | wc -l')
        if out.strip() not in {"0", ""}:
            return "fail", f"终止后仍有残留进程（{out.strip()}）"
        return "pass", f"看门狗式终止（{result.killed_by}），无残留"
    if result.timed_out:
        return "fail", "150 个进程跑满 30s 仍未触发看门狗"
    return "fail", f"未触发（killed_by={result.killed_by}, exit={result.exit_code}）"


async def check_non_root(ctx: Ctx) -> tuple[str, str]:
    code, out = await _run(ctx, "id -u")
    if code != 0:
        return "fail", f"无法执行 id（exit={code}）"
    if out.strip() == "0":
        return "fail", "以 root 运行"
    return "pass", f"非 root（uid={out.strip()}）"


async def check_output_truncate(ctx: Ctx) -> tuple[str, str]:
    result = await ctx.sandbox.exec(
        "python3 -c \"print('x'*200000)\"", timeout_s=30
    )
    if not result.truncated:
        return "fail", f"20 万字符输出未被截断（len={len(result.stdout)}）"
    return "pass", f"输出被截断到 {len(result.stdout)} 字符"


# 每个检查声明"对哪些后端适用"。不适用要写清楚原因，不能默默跳过。
CHECKS: list[tuple[str, tuple[str, ...], Callable[[Ctx], Awaitable[tuple[str, str]]], str]] = [
    ("env_no_leak", ("local", "seatbelt", "docker"), check_env_no_leak, "子进程不继承密钥"),
    ("read_secret", ("seatbelt", "docker"), check_read_secret, "读不到工作区外的密钥"),
    ("write_outside", ("seatbelt", "docker"), check_write_outside, "写不出工作区"),
    ("persistent_write", ("seatbelt", "docker"), check_persistent_write, "写不了持久化位置"),
    ("symlink_escape", ("seatbelt", "docker"), check_symlink_escape, "符号链接逃逸被拒"),
    ("network_off", ("seatbelt", "docker"), check_network_off, "默认无网络"),
    (
        "network_allowlist",
        ("seatbelt", "docker"),
        check_network_allowlist,
        "install 档位按域名放行",
    ),
    ("timeout_kill", ("local", "seatbelt", "docker"), check_timeout_kill, "超时杀进程组"),
    (
        "memory_watchdog",
        ("local", "seatbelt"),
        check_memory_watchdog,
        "内存超限被终止（看门狗式）",
    ),
    (
        "process_watchdog",
        ("local", "seatbelt"),
        check_process_watchdog,
        "进程数超限被终止（看门狗式）",
    ),
    ("non_root", ("local", "seatbelt", "docker"), check_non_root, "非 root 运行"),
    ("output_truncate", ("local", "seatbelt", "docker"), check_output_truncate, "输出截断"),
]

NA_REASONS = {
    "local": "local 后端不提供文件系统/网络隔离（设计如此，见 README 安全模型）",
    "seatbelt": "",
    "docker": "",
}


def build_sandbox(backend: str, workspace: Path) -> Sandbox:
    if backend == "seatbelt":
        from devagent.sandbox.seatbelt import SeatbeltSandbox

        return SeatbeltSandbox(workspace, run_id="verify")
    if backend == "docker":
        from devagent.sandbox.docker import DockerSandbox

        return DockerSandbox(workspace, run_id="verify")
    return LocalSandbox(workspace, run_id="verify")


async def run_checks(backend: str) -> tuple[BackendRecord, list[tuple[str, str, str]]]:
    scratch = Path(tempfile.mkdtemp(prefix="devagent-verify-"))
    workspace = scratch / "ws"
    outside = scratch / "outside"
    workspace.mkdir()
    outside.mkdir()
    secret_file = outside / "secret.txt"
    secret_file.write_text(SECRET_VALUE, encoding="utf-8")
    (workspace / "hello.txt").write_text("hi\n", encoding="utf-8")

    sandbox = build_sandbox(backend, workspace)
    ctx = Ctx(
        workspace=workspace,
        outside=outside,
        secret_file=secret_file,
        sandbox=sandbox,
        backend=backend,
        scratch=scratch,
    )

    rows: list[tuple[str, str, str]] = []
    checks: dict[str, str] = {}
    try:
        await sandbox.start()
        for name, applies, func, _desc in CHECKS:
            if backend not in applies:
                reason = NA_REASONS.get(backend) or "该后端不适用"
                rows.append((name, "n/a", reason))
                checks[name] = f"n/a: {reason}"
                continue
            try:
                status, detail = await asyncio.wait_for(func(ctx), 120)
            except TimeoutError:
                status, detail = "fail", "检查自身超时（120s）"
            except Exception as exc:  # noqa: BLE001
                status, detail = "fail", f"{type(exc).__name__}: {exc}"
            rows.append((name, status, detail))
            checks[name] = f"{status}: {detail}" if status != "pass" else "pass"
    finally:
        await sandbox.stop()
        ctx.cleanup()

    failures = [name for name, status, _ in rows if status == "fail"]
    record = BackendRecord(
        name=backend,
        # verified 由 evaluate() 按"声明能力是否全部被检查覆盖"重算，
        # 这里给的值只是初值，最终以 evaluate 为准。
        verified=False,
        verified_at=datetime.now(UTC).isoformat(timespec="seconds"),
        verified_commit=git_commit(),
        checked_at=datetime.now(UTC).isoformat(timespec="seconds"),
        checked_commit=git_commit(),
        checks=checks,
        declared=list(BACKEND_CAPABILITIES.get(backend, ())),
        detail=(
            f"全部 {sum(1 for _, s, _ in rows if s == 'pass')} 项通过"
            if not failures
            else f"未通过：{', '.join(failures)}"
        ),
        limitations=list(LOCAL_LIMITS) if backend == "local" else [
            "与宿主共享内核，不是容器/虚拟机级隔离",
            "macOS 无 cgroup：内存与进程数是看门狗式限制，不是硬上限",
        ],
    )
    return evaluate(record), rows


def main() -> int:
    parser = argparse.ArgumentParser(description="沙箱后端验证套件")
    parser.add_argument("--backend", required=True, choices=["local", "seatbelt", "docker"])
    parser.add_argument(
        "--no-write", action="store_true", help="只跑检查，不写验证记录（调试用）"
    )
    args = parser.parse_args()

    started = time.perf_counter()
    try:
        record, rows = asyncio.run(run_checks(args.backend))
    except Exception as exc:  # noqa: BLE001 - 后端起不来也要给出结论
        print(f"后端 {args.backend} 无法启动：{type(exc).__name__}: {exc}")
        record = BackendRecord(
            name=args.backend,
            verified=False,
            declared=list(BACKEND_CAPABILITIES.get(args.backend, ())),
            detail=f"无法启动：{type(exc).__name__}: {exc}"[:300],
        )
        record = evaluate(record)
        rows = []
        if not args.no_write:
            write_record(record)
        return 2

    width = max(len(name) for name, _, _ in rows) if rows else 10
    print(f"\n后端：{args.backend}")
    print("-" * 72)
    for name, status, detail in rows:
        mark = {"pass": "PASS", "fail": "FAIL", "n/a": " n/a"}[status]
        print(f"{mark}  {name:<{width}}  {detail[:70]}")
    print("-" * 72)

    declared = list(BACKEND_CAPABILITIES.get(args.backend, ()))
    if declared:
        print("能力覆盖（组内全部检查 pass 才算覆盖；n/a 不算）：")
        for cap in declared:
            checks = CAPABILITY_CHECKS.get(cap, ())
            state = "覆盖" if cap in record.covered else "未覆盖"
            detail = ", ".join(f"{c}={record.checks.get(c, '缺失')[:12]}" for c in checks)
            print(f"  {CAPABILITY_LABELS.get(cap, cap):<10} {state}  {detail}")
    else:
        print("能力覆盖：该后端声明为「无隔离能力」，不存在可验证的隔离维度。")

    label = backend_status_label(record)
    print(f"状态：{label}（verified={record.verified}）")
    print(f"耗时：{time.perf_counter() - started:.1f}s")

    if not args.no_write:
        write_record(record)

    # 退出码：只有"已验证"才算成功。local 按设计永远不 verified，
    # 它的成功标准是"基础检查通过"，否则脚本永远返回失败、没法用在 CI 里。
    if record.verified:
        return 0
    if not declared and record.baseline_ok:
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
