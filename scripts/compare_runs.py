#!/usr/bin/env python3
"""修复前后对比：同一批任务、同一配置下的通过率/步数/tokens 变化。

口径与验收报告一致：
- 单次通过率 = 通过次数 / 实际执行次数（跳过不进分母）；
- 稳定任务率 = 全部重复都通过的任务数 / 实际执行任务数；
- 步数与 tokens 取通过的那些尝试的均值（失败的重试更长，混进去会误导）。

用法：
    uv run python scripts/compare_runs.py --before A.json --after B.json --out diff.md
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from devagent.eval.runner import EvalSummary, TaskOutcome


def _rate(item: TaskOutcome) -> tuple[int, int]:
    passed = sum(1 for attempt in item.attempts if attempt.status == "pass")
    executed = sum(1 for attempt in item.attempts if attempt.status != "skip")
    return passed, executed


def _mean_steps(item: TaskOutcome) -> float:
    passed = [attempt.steps for attempt in item.attempts if attempt.status == "pass"]
    return sum(passed) / len(passed) if passed else 0.0


def _mean_tokens(item: TaskOutcome) -> float:
    passed = [attempt.tokens for attempt in item.attempts if attempt.status == "pass"]
    return sum(passed) / len(passed) if passed else 0.0


def compare(before: EvalSummary, after: EvalSummary) -> str:
    tasks = [item.task_id for item in before.results]
    for item in after.results:
        if item.task_id not in tasks:
            tasks.append(item.task_id)

    lines = [
        "# 修复前后对比",
        "",
        "| 配置 | 修复前 | 修复后 |",
        "|---|---|---|",
        f"| commit | `{before.commit or '-'}` | `{after.commit or '-'}` |",
        f"| 后端 | `{before.backend or '-'}` | `{after.backend or '-'}` |",
        f"| --jobs | {before.jobs} | {after.jobs} |",
        f"| --repeat | {before.repeat} | {after.repeat} |",
        f"| 模型 | `{before.model or '-'}` | `{after.model or '-'}` |",
        "",
        "| 任务 | 修复前单次通过率 | 修复后单次通过率 | 变化 | 步数（前→后） | tokens（前→后） |",
        "|---|---|---|---|---|---|",
    ]
    for task in tasks:
        old = next((item for item in before.results if item.task_id == task), None)
        new = next((item for item in after.results if item.task_id == task), None)
        old_passed, old_n = _rate(old) if old else (0, 0)
        new_passed, new_n = _rate(new) if new else (0, 0)
        old_rate = old_passed / old_n if old_n else 0.0
        new_rate = new_passed / new_n if new_n else 0.0
        delta = f"{(new_rate - old_rate) * 100:+.0f}pt" if old_n and new_n else "-"
        steps = (
            f"{_mean_steps(old):.0f} → {_mean_steps(new):.0f}" if old and new else "-"
        )
        tokens = (
            f"{_mean_tokens(old):,.0f} → {_mean_tokens(new):,.0f}" if old and new else "-"
        )
        lines.append(
            f"| `{task}` | {old_rate:.0%}（{old_passed}/{old_n}） | "
            f"{new_rate:.0%}（{new_passed}/{new_n}） | {delta} | {steps} | {tokens} |"
        )

    lines += [
        "",
        "## 汇总",
        "",
        f"- 修复前：单次通过率 {before.single_run_pass_rate:.0%}"
        f"（{before.passed_attempts}/{before.executed_attempts}），"
        f"稳定任务率 {before.stable_task_rate:.0%}",
        f"- 修复后：单次通过率 {after.single_run_pass_rate:.0%}"
        f"（{after.passed_attempts}/{after.executed_attempts}），"
        f"稳定任务率 {after.stable_task_rate:.0%}",
        "",
        "两组必须使用相同的 `--jobs`；不同任务版本的样本不可直接比较。",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="修复前后对比")
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    before = EvalSummary.model_validate_json(args.before.read_text(encoding="utf-8"))
    after = EvalSummary.model_validate_json(args.after.read_text(encoding="utf-8"))
    text = compare(before, after)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"写入 {args.out}")
    else:
        print(text)
    if before.jobs != after.jobs:
        print(
            f"警告：--jobs 不一致（{before.jobs} vs {after.jobs}），对比无效",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
