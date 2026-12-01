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
import time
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

cmd, port, path, smoke, timeout, port_env = (
    sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4],
    int(sys.argv[5]), sys.argv[6],
)
env = dict(os.environ)
env[port_env] = str(port)
env["PORT"] = str(port)
log = open("server.log", "wb")
proc = subprocess.Popen(cmd, shell=True, start_new_session=True, env=env,
                        stdout=log, stderr=subprocess.STDOUT)
deadline = time.time() + timeout
try:
    healthy = False
    while time.time() < deadline:
        if proc.poll() is not None:
            print("SERVER_EXITED", proc.returncode)
            sys.exit(1)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as resp:
                if resp.status < 400:
                    print("HEALTH_OK", resp.status)
                    healthy = True
                    break
        except Exception:
            pass
        time.sleep(0.5)
    if not healthy:
        print("HEALTH_TIMEOUT")
        sys.exit(1)

    # 冒烟：健康检查只证明"端口开着"，再请求一次业务路径，确认真的返回内容
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{smoke}", timeout=5) as resp:
            body = resp.read(2048)
            print("SMOKE_OK", resp.status, len(body))
            sys.exit(0 if resp.status < 400 else 1)
    except Exception as exc:
        print("SMOKE_FAIL", type(exc).__name__)
        sys.exit(1)
finally:
    try:
        os.killpg(os.getpgid(proc.pid), 15)
    except Exception:
        pass
    time.sleep(0.3)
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
            clean_dir = _reset_clean_dir(clean_dir)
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

    def _resolve_dev_server(self, state: RunState, workspace: Path) -> Any:
        """启动命令的优先级：任务声明 > 仓库里的 .devagent/serve.json > 语言配置。

        为什么允许任务声明：同一个语言下，FastAPI 与 Flask 的启动命令不一样，
        语言级配置猜不准。任务声明是最精确的；`.devagent/serve.json` 让 agent
        自己写清"我建的这个项目怎么起"。
        """
        from devagent.lang.models import DevServerSpec

        if state.dev_server:
            try:
                return DevServerSpec.model_validate(state.dev_server)
            except ValueError:
                pass
        manifest = workspace / ".devagent" / "serve.json"
        if manifest.is_file():
            try:
                return DevServerSpec.model_validate_json(manifest.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                pass
        return self.language.dev_server if self.language else None

    async def _check_server(
        self,
        sandbox: LocalSandbox,
        state: RunState,
        checks: dict[str, bool | None],
        details: dict[str, dict[str, Any]],
    ) -> None:
        workspace = Path(sandbox.host_path("."))
        server = self._resolve_dev_server(state, workspace)
        if server is None:
            checks["run"] = None
            details["run"] = {
                "skipped": True,
                "reason": (
                    "没有 dev_server 配置"
                    "（任务未声明、仓库无 .devagent/serve.json、语言配置也没有）"
                ),
            }
            return

        port = server.port or _free_port()
        helper = workspace / ".devagent_health.py"
        helper.write_text(HEALTH_HELPER, encoding="utf-8")
        try:
            result = await sandbox.exec(
                f"python3 .devagent_health.py {_quote(server.cmd)} "
                f"{port} {_quote(server.health_path)} {_quote(server.smoke_path)} "
                f"{server.startup_timeout_s} {_quote(server.port_env)}",
                timeout_s=float(server.startup_timeout_s) + 30,
            )
        finally:
            helper.unlink(missing_ok=True)

        checks["run"] = "HEALTH_OK" in result.stdout and "SMOKE_OK" in result.stdout
        details["run"] = {
            "command": server.cmd,
            "port": port,
            "health_path": server.health_path,
            "smoke_path": server.smoke_path,
            "ok": checks["run"],
            "output": result.stdout[-MAX_TAIL:],
            "log_tail": _read_tail(workspace / "server.log"),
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


def _free_port() -> int:
    """向系统要一个空闲端口。并发评测时固定端口会互相踩。"""
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _read_tail(path: Path, limit: int = 800) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-limit:]
    except OSError:
        return ""


def _reset_clean_dir(path: Path) -> Path:
    """清空干净副本目录；删不掉就换一个全新的目录。

    为什么不是"删不掉就报错"：某些环境有安全删除守卫（一次删几千个文件会被拦），
    而这里的目的只是"拿到一个干净目录"，换名字同样达到目的，没必要让整个交付失败。
    """
    try:
        shutil.rmtree(path)
        return path
    except OSError as exc:
        log.warning("clean_dir_rmtree_failed", path=str(path), error=str(exc))
        fresh = path.with_name(f"{path.name}-{int(time.time() * 1000) % 100000}")
        shutil.rmtree(fresh, ignore_errors=True)
        return fresh


def clean_dir_for(store: StateStore) -> Path:
    """干净副本目录。

    带时间戳后缀：每次 DoD 都用一个全新的目录，**不需要先删旧的**。
    原因很实际——某些环境有安全删除守卫，一次删几千个文件会被拦下并中断整个流程；
    而这里的目的只是"拿到一个干净目录"，换个新名字同样达到目的。
    """
    stamp = int(time.time() * 1000) % 1_000_000
    return store.run_dir.parent / f"{store.run_id}-dod-{stamp}"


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
