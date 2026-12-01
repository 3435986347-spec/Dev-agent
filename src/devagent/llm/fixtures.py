"""dry-run 的固定夹具响应器。

用途：在没有模型密钥、没有沙箱的情况下，把状态机的八个阶段完整走一遍。

边界（必须说清楚）：
- 产物是**固定样例**，不是模型生成能力；
- 生成的文件首行带 `由 dry-run 固定夹具生成` 标记，避免被误认为真实产出；
- 只在 `--provider mock --dry-run` 下使用。
"""

from __future__ import annotations

import json
import re
from typing import Any

from devagent.core.types import Usage
from devagent.llm.base import LLMRequest, LLMResponse, ToolCall

FIXTURE_MARK = "# 由 dry-run 固定夹具生成，非模型产出"

CALC_PY = f'''{FIXTURE_MARK}
"""四则运算核心。"""

from __future__ import annotations


def add(a: float, b: float) -> float:
    return a + b


def sub(a: float, b: float) -> float:
    return a - b


def mul(a: float, b: float) -> float:
    return a * b


def div(a: float, b: float) -> float:
    if b == 0:
        raise ValueError("除数不能为 0")
    return a / b
'''

CLI_PY = f'''{FIXTURE_MARK}
"""命令行入口：python cli.py add 1 2"""

from __future__ import annotations

import argparse
import sys

from calc import add, div, mul, sub

OPS = {{"add": add, "sub": sub, "mul": mul, "div": div}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="calc")
    parser.add_argument("op", choices=sorted(OPS))
    parser.add_argument("a", type=float)
    parser.add_argument("b", type=float)
    args = parser.parse_args(argv)
    try:
        print(OPS[args.op](args.a, args.b))
    except ValueError as exc:
        print(f"错误: {{exc}}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

TEST_PY = f'''{FIXTURE_MARK}
from __future__ import annotations

import pytest

from calc import add, div, mul, sub


def test_add() -> None:
    assert add(1, 2) == 3


def test_sub() -> None:
    assert sub(5, 3) == 2


def test_mul() -> None:
    assert mul(3, 4) == 12


def test_div() -> None:
    assert div(8, 2) == 4


def test_div_by_zero() -> None:
    with pytest.raises(ValueError):
        div(1, 0)
'''

README_MD = f"""<!-- {FIXTURE_MARK} -->
# 计算器 CLI

## 安装

无需第三方依赖（测试需要 pytest）。

## 运行

```bash
python cli.py add 1 2
```

## 测试

```bash
python -m pytest -q
```
"""


def _spec() -> dict[str, Any]:
    return {
        "questions": [],
        "spec": {
            "goal": "做一个 Python 命令行计算器，支持加减乘除",
            "scope_in": ["支持 add/sub/mul/div 四个子命令", "除零时给出错误提示"],
            "scope_out": ["表达式解析", "图形界面"],
            "acceptance": ["python -m pytest -q 退出码 0", "python cli.py add 1 2 输出 3.0"],
            "assumptions": ["只做二元运算", "使用 argparse，不引入第三方 CLI 框架"],
        },
    }


def _design() -> dict[str, Any]:
    return {
        "stack": {
            "language": "python",
            "framework": "",
            "storage": "",
            "frontend": "",
            "notes": "标准库",
        },
        "modules": [
            {"name": "core", "responsibility": "四则运算核心逻辑", "files": ["calc.py"]},
            {"name": "cli", "responsibility": "命令行参数解析与输出", "files": ["cli.py"]},
        ],
        "interfaces": [
            {"kind": "python", "spec": "add/sub/mul/div(a: float, b: float) -> float"},
            {"kind": "cli", "spec": "python cli.py <op> <a> <b> -> stdout 数字"},
        ],
        "test_plan": [
            {"level": "unit", "target": "calc", "cases": ["四则运算结果正确", "除零抛 ValueError"]},
        ],
        "risks": [{"risk": "浮点精度", "mitigation": "测试用整数用例，文档说明浮点误差"}],
        "open_questions": [],
    }


def _plan() -> dict[str, Any]:
    return {
        "tasks": [
            {
                "id": "T1",
                "title": "实现运算核心",
                "goal": "新建 calc.py，提供 add/sub/mul/div",
                "files": ["calc.py"],
                "acceptance": "python -c 'from calc import add; assert add(1,2)==3'",
                "deps": [],
            },
            {
                "id": "T2",
                "title": "实现命令行入口",
                "goal": "新建 cli.py，用 argparse 解析 op/a/b",
                "files": ["cli.py"],
                "acceptance": "python cli.py add 1 2",
                "deps": ["T1"],
            },
            {
                "id": "T3",
                "title": "补测试与 README",
                "goal": "新建 tests/test_calc.py 与 README.md",
                "files": ["tests/test_calc.py", "README.md"],
                "acceptance": "python -m pytest -q",
                "deps": ["T1"],
            },
        ]
    }


def _patch_plan(task_id: str) -> dict[str, Any]:
    if task_id == "T1":
        return {
            "files": [{"path": "calc.py", "content": CALC_PY}],
            "notes": "四则运算，除零抛 ValueError",
        }
    if task_id == "T2":
        return {
            "files": [{"path": "cli.py", "content": CLI_PY}],
            "notes": "argparse 解析子命令",
        }
    return {
        "files": [
            {"path": "tests/test_calc.py", "content": TEST_PY},
            {"path": "README.md", "content": README_MD},
        ],
        "notes": "覆盖四则运算与除零",
    }


def _readme() -> dict[str, Any]:
    return {
        "title": "计算器 CLI",
        "body": "## 安装\n\n无第三方依赖。\n\n## 运行\n\n```bash\npython cli.py add 1 2\n```\n\n"
        "## 测试\n\n```bash\npython -m pytest -q\n```\n",
    }


def _payload(schema: str, task: str) -> dict[str, Any]:
    if schema == "ClarifyResult":
        return _spec()
    if schema == "DesignDoc":
        return _design()
    if schema == "PlanDoc":
        return _plan()
    if schema == "PatchPlan":
        match = re.search(r"T\d+", task)
        return _patch_plan(match.group(0) if match else "T1")
    if schema == "TestReport":
        return {"verdict": "pass", "commands": ["test_run:test"], "failures": []}
    if schema == "RootCause":
        return {
            "hypothesis": "夹具模式下的占位根因",
            "evidence": ["dry-run 不产生真实失败"],
            "fix_plan": ["无需修复"],
            "confidence": 0.5,
        }
    if schema == "ReviewReport":
        return {
            "verdict": "pass",
            "summary": "dry-run 夹具产物，仅用于验证流程",
            "findings": [],
        }
    if schema == "ReadmeDoc":
        return _readme()
    return {}


class FixtureResponder:
    """按 schema 名路由的固定响应器。"""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, req: LLMRequest) -> LLMResponse:
        self.calls += 1
        schema = req.metadata.get("schema", "")
        task = req.metadata.get("task", "")
        payload = _payload(schema, task)
        usage = Usage(
            prompt_tokens=max(1, sum(len(m.content or "") for m in req.messages) // 3),
            completion_tokens=max(1, len(str(payload)) // 3),
            calls=1,
        )
        if req.tools:
            return LLMResponse(
                tool_calls=[
                    ToolCall(id=f"call_{self.calls}", name="emit_result", arguments=payload)
                ],
                finish_reason="tool_calls",
                usage=usage,
                model="fixture",
            )
        return LLMResponse(
            text=json.dumps(payload, ensure_ascii=False),
            finish_reason="stop",
            usage=usage,
            model="fixture",
        )
