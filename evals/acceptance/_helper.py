"""黑盒验收脚本的公共工具。

每个 `check.py` 都只做一件事：**用产物的对外接口验证行为**，不看 agent 写的测试。
用法：

    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from _helper import expect, main, run, workspace_from_argv

    def check(ws):
        result = run(ws, "uv run --no-sync calc add 2 3")
        expect(result.returncode == 0, "退出码非 0")
        expect("5" in result.stdout, f"输出不对: {result.stdout!r}")

    main(check)
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path


def workspace_from_argv() -> Path:
    if len(sys.argv) < 2:
        raise SystemExit("用法: check.py <workspace>")
    return Path(sys.argv[1]).resolve()


def run(
    workspace: Path,
    cmd: str | list[str],
    *,
    timeout_s: float = 240.0,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """在工作区里跑一条命令。失败不抛异常，由调用方断言。"""
    shell = isinstance(cmd, str)
    # 不能继承 VIRTUAL_ENV：DevAgent 自己跑在 uv 里，子项目再跑 uv 会警告
    # "VIRTUAL_ENV does not match the project environment"，还可能解析到错误的解释器。
    child_env = dict(os.environ if env is None else env)
    child_env.pop("VIRTUAL_ENV", None)
    child_env.pop("PYTHONHOME", None)
    return subprocess.run(
        cmd,
        shell=shell,
        cwd=str(workspace),
        capture_output=True,
        text=True,
        timeout=timeout_s,
        env=child_env,
        check=False,
    )


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"FAIL: {message}")


def main(check: Callable[[Path], None]) -> None:
    workspace = workspace_from_argv()
    try:
        check(workspace)
    except SystemExit:
        raise
    except Exception as exc:
        raise SystemExit(f"FAIL: {type(exc).__name__}: {exc}") from exc
    print("PASS")
