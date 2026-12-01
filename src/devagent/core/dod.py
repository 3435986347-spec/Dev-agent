"""完成定义（DoD）校验器：在**干净副本**里重新走一遍安装/构建/测试/启动。

为什么不能直接用 run 的工作区：
- 那里有 `.venv`、`node_modules`、缓存，能跑不代表别人拉下来能跑；
- 那里可能被 agent 手工改过（比如直接塞了个 .pyc 或临时改路径）。

所以：复制一份干净副本 → 在新沙箱里按语言配置重跑 → 全绿才算过。

启动检查用一次性脚本（`HEALTH_HELPER`）完成：在独立 session 里起服务、
轮询健康检查、结束时 `killpg` 清理。这样不会留孤儿进程，也不会挂住管道。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import structlog

from devagent.core.events import EventSink
from devagent.core.state import StateStore, _iter_files
from devagent.core.types import EventKind, Phase, RunState
from devagent.lang.models import LanguageConfig
from devagent.sandbox.local import LocalSandbox

log = structlog.get_logger(__name__)

DOD_KEYS: tuple[str, ...] = ("install", "build", "test", "run", "readme")
MAX_TAIL = 1500

HEALTH_HELPER = '''\
import os, subprocess, sys, time, urllib.request

cmd, port, path, timeout = sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
log = open("server.log", "wb")
proc = subprocess.Popen(cmd, shell=True, start_new_session=True,
                        stdout=log, stderr=subprocess.STDOUT)
deadline = time.time() + timeout
try:
    while time.time() < deadline:
        if proc.poll() is not None:
            print("SERVER_EXITED", proc.returncode)
            sys.exit(1)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as resp:
                if resp.status < 400:
                    print("HEALTH_OK", resp.status)
                    sys.exit(0)
        except Exception:
            pass
        time.sleep(0.5)
    print("HEALTH_TIMEOUT")
    sys.exit(1)
finally:
    try:
        os.killpg(os.getpgid(proc.pid), 15)
    except Exception:
        pass
    time.sleep(0.2)
    try:
        os.killpg(os.getpgid(proc.pid), 9)
    except Exception:
        pass
    log.close()
'''


class DoDChecker:
    def __init__(
        self,
        store: StateStore,
        language: LanguageConfig | None,
        *,
        events: EventSink | None = None,
    ) -> None:
        self.store = store
        self.language = language
        self.events = events

    # ------------------------------------------------------------------ #
    async def run(self, state: RunState, *, clean_dir: Path) -> dict[str, Any]:
        """在 clean_dir 里执行全部检查，返回结果字典（可直接写 dod.json）。"""
        checks: dict[str, bool | None] = {key: None for key in DOD_KEYS}
        details: dict[str, dict[str, Any]] = {}

        # 拷贝是同步 IO：副本通常只有几十个文件，不值得为它开线程
        if clean_dir.exists():  # noqa: ASYNC240
            shutil.rmtree(clean_dir)
        self._copy_clean(clean_dir)

        readme = clean_dir / "README.md"
        checks["readme"] = readme.is_file() and self._readme_has_sections(readme)
        details["readme"] = {
            "path": "README.md",
            "ok": checks["readme"],
            "reason": "" if checks["readme"] else "README 缺失或缺少 安装/运行/测试 三节",
        }

        sandbox = LocalSandbox(clean_dir, run_id=f"{state.run_id}-dod")
        await sandbox.start()
        try:
            if self.language is None:
                details["_note"] = {"reason": "未识别语言，无法执行 install/build/test"}
            else:
                await self._run_suites(sandbox, state, checks, details)
                await self._check_server(sandbox, state, checks, details)
        finally:
            await sandbox.stop()

        # None = 该语言没有这项检查（例如 CLI 项目没有 dev_server），不算失败
        verified = not any(value is False for value in checks.values())
        result: dict[str, Any] = {
            "run_id": state.run_id,
            "language": self.language.id if self.language else None,
            "checks": checks,
            "details": details,
            "verified": verified,
            "clean_dir": str(clean_dir),
        }
        self.store.write_artifact("dod.json", json.dumps(result, ensure_ascii=False, indent=2))
        self._emit(state, result)
        return result

    # ------------------------------------------------------------------ #
    def _copy_clean(self, target: Path) -> None:
        source = self.store.workspace
        target.mkdir(parents=True, exist_ok=True)
        for path in _iter_files(source):
            relative = path.relative_to(source)
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)

    @staticmethod
    def _readme_has_sections(path: Path) -> bool:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        return all(keyword in text for keyword in ("安装", "运行", "测试"))

    async def _run_suites(
        self,
        sandbox: LocalSandbox,
        state: RunState,
        checks: dict[str, bool | None],
        details: dict[str, dict[str, Any]],
    ) -> None:
        assert self.language is not None
        for key in ("install", "build", "test"):
            cmd = self.language.command_for(key)
            if cmd is None:
                checks[key] = True if key == "build" else None
                details[key] = {"skipped": True, "reason": "语言配置未提供该命令"}
                continue

            result = await sandbox.exec(cmd.cmd, timeout_s=float(cmd.timeout_s))
            passed = result.exit_code == 0
            checks[key] = passed or (cmd.optional and not result.timed_out)
            details[key] = {
                "command": cmd.cmd,
                "exit_code": result.exit_code,
                "timed_out": result.timed_out,
                "optional": cmd.optional,
                "ok": checks[key],
                "tail": (result.stderr or result.stdout)[-MAX_TAIL:],
            }
            self._event(state, key, passed, cmd.cmd, result.exit_code)
            if not passed and key == "install":
                # 装不上就别往下跑了，否则 build/test 的失败都是噪音
                break

    async def _check_server(
        self,
        sandbox: LocalSandbox,
        state: RunState,
        checks: dict[str, bool | None],
        details: dict[str, dict[str, Any]],
    ) -> None:
        assert self.language is not None
        server = self.language.dev_server
        if server is None:
            checks["run"] = None
            details["run"] = {"skipped": True, "reason": "语言配置未提供 dev_server"}
            return

        helper = Path(sandbox.host_path(".")) / ".devagent_health.py"
        helper.write_text(HEALTH_HELPER, encoding="utf-8")
        try:
            result = await sandbox.exec(
                f"python3 .devagent_health.py {_quote(server.cmd)} "
                f"{server.port} {_quote(server.health_path)} {server.startup_timeout_s}",
                timeout_s=float(server.startup_timeout_s) + 30,
            )
        finally:
            helper.unlink(missing_ok=True)

        checks["run"] = "HEALTH_OK" in result.stdout
        details["run"] = {
            "command": server.cmd,
            "port": server.port,
            "health_path": server.health_path,
            "ok": checks["run"],
            "output": result.stdout[-MAX_TAIL:],
            "log_tail": _read_tail(sandbox.host_path("server.log")),
        }
        self._event(state, "run", bool(checks["run"]), server.cmd, result.exit_code)

    # ------------------------------------------------------------------ #
    def _event(
        self, state: RunState, name: str, passed: bool, command: str, exit_code: int
    ) -> None:
        if self.events is None:
            return
        self.events.append(
            EventKind.DECISION,
            phase=Phase.DELIVER,
            step=state.step,
            payload={
                "decision": "dod_check",
                "check": name,
                "ok": passed,
                "command": command,
                "exit_code": exit_code,
            },
        )

    def _emit(self, state: RunState, result: dict[str, Any]) -> None:
        if self.events is None:
            return
        self.events.append(
            EventKind.DECISION,
            phase=Phase.DELIVER,
            step=state.step,
            payload={
                "decision": "dod_result",
                "verified": result["verified"],
                "checks": result["checks"],
            },
        )


def _quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


def _read_tail(path: Path, limit: int = 800) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-limit:]
    except OSError:
        return ""


def clean_dir_for(store: StateStore) -> Path:
    return store.run_dir.parent / f"{store.run_id}-dod"


async def verify_dod(
    store: StateStore,
    *,
    language: LanguageConfig | None = None,
    events: EventSink | None = None,
) -> dict[str, Any]:
    state = store.load()
    checker = DoDChecker(store, language, events=events)
    return await checker.run(state, clean_dir=clean_dir_for(store))


def summarize(result: dict[str, Any]) -> str:
    checks = result.get("checks", {})
    parts = []
    for key in DOD_KEYS:
        value = checks.get(key)
        parts.append(f"{key}={'✓' if value is True else '✗' if value is False else '—'}")
    return " ".join(parts)


__all__ = ["DOD_KEYS", "DoDChecker", "clean_dir_for", "summarize", "verify_dod"]
