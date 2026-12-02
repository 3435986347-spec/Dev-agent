"""黑盒验收：在 agent 工作区**之外**运行评测器自己的检查。

为什么需要它：现有判定基于"agent 自己写的测试 + 评测器重跑同一套测试"。
如果 agent 把测试写得很弱（只测 happy path），重跑仍然是绿的。
黑盒验收不看 agent 的测试，只看**产物的对外行为**：

- CLI 任务：喂输入、比输出与退出码；
- 库任务：调公开 API，断言返回值/异常；
- 服务任务：起服务、发 HTTP 请求。

脚本放在 `evals/acceptance/<task_id>/check.py`，运行时以临时目录为 cwd，
把工作区路径作为 argv[1] 传入——agent 在工作期间完全看不到这些文件。
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from devagent.sandbox.limits import toolchain_path

ACCEPTANCE_DIR = Path("evals/acceptance")


def script_for(task_id: str) -> Path | None:
    candidate = ACCEPTANCE_DIR / task_id / "check.py"
    return candidate if candidate.is_file() else None


def run_acceptance(
    task_id: str,
    workspace: Path,
    *,
    timeout_s: float = 300.0,
    detail_path: Path | None = None,
) -> tuple[bool, str] | None:
    """返回 (是否通过, 说明)；没有验收脚本时返回 None（不冒充通过）。"""
    script = script_for(task_id)
    if script is None:
        return None
    # 验收脚本要调 go/cargo/npm：启动 agent 的 shell 未必把这些 bin 放进 PATH
    env = dict(os.environ)
    env["PATH"] = toolchain_path(env.get("PATH"))
    with tempfile.TemporaryDirectory(prefix="devagent-acceptance-") as scratch:
        try:
            proc = subprocess.run(
                [sys.executable, str(script.resolve()), str(workspace.resolve())],
                cwd=scratch,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return False, f"验收脚本超时（{timeout_s:.0f}s）"
        except OSError as exc:
            return False, f"验收脚本无法执行: {exc}"
    output = f"{proc.stdout}\n{proc.stderr}".strip()
    if detail_path is not None:
        # 把完整 stdout/stderr 落到 run 目录：失败归因要能读到验收脚本自己说了什么
        try:
            detail_path.parent.mkdir(parents=True, exist_ok=True)
            detail_path.write_text(
                f"exit={proc.returncode}\n--- stdout ---\n{proc.stdout}\n"
                f"--- stderr ---\n{proc.stderr}\n",
                encoding="utf-8",
            )
        except OSError:
            pass
    if proc.returncode == 0:
        return True, output[-600:]
    return False, (output or f"退出码 {proc.returncode}")[-900:]


__all__ = ["ACCEPTANCE_DIR", "run_acceptance", "script_for"]
