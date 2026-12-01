"""预算、错误签名、循环检测、策略升级。

这是"防失控"的实现层。四个部件各管一件事：
- BudgetTracker：还能不能继续（步数/token/成本/墙钟）
- ErrorSigner：两次失败是不是同一个错（归一化签名）
- LoopDetector：是不是在原地打转（工具 + 参数指纹滑窗）
- StrategyEscalator：同一个错重复出现时，下一步该换什么招
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter, deque
from typing import Any

from devagent.core.types import Budget, RunState
from devagent.errors import BudgetExceededError

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_ABS_PATH = re.compile(r"(?<![\w./-])(?:/[\w.\-+]+){2,}")
_HEX = re.compile(r"\b0x[0-9a-fA-F]{4,}\b")
_LINE_COL = re.compile(r":\d+(?::\d+)?")
_DURATION = re.compile(r"\b\d+(?:\.\d+)?\s*(?:ms|s|sec|secs|seconds)\b")
_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
_ERROR_HINT = re.compile(
    r"(Error|Exception|FAILED|failed|error:|assert|Traceback|panic|undefined)", re.IGNORECASE
)


class BudgetTracker:
    """基于单调时钟的预算守门人。

    每次进入 step 前调用 `check`，超限直接抛 BudgetExceededError，由 Runner 转成终态。
    """

    def __init__(self, budget: Budget, *, started_at: float | None = None) -> None:
        self.budget = budget
        self._started_at = time.monotonic() if started_at is None else started_at

    @property
    def elapsed_s(self) -> float:
        return time.monotonic() - self._started_at

    def check(self, state: RunState) -> None:
        if state.step > self.budget.max_steps:
            raise BudgetExceededError("steps", self.budget.max_steps, state.step)
        if state.usage.total_tokens > self.budget.max_tokens:
            raise BudgetExceededError(
                "tokens", self.budget.max_tokens, state.usage.total_tokens
            )
        if state.usage.cost_usd > self.budget.max_cost_usd:
            raise BudgetExceededError("cost", self.budget.max_cost_usd, state.usage.cost_usd)
        if self.elapsed_s > self.budget.max_wall_clock_s:
            raise BudgetExceededError(
                "wall_clock", self.budget.max_wall_clock_s, self.elapsed_s
            )

    def snapshot(self, state: RunState) -> dict[str, float]:
        return {
            "steps": state.step,
            "max_steps": self.budget.max_steps,
            "tokens": state.usage.total_tokens,
            "max_tokens": self.budget.max_tokens,
            "cost_usd": round(state.usage.cost_usd, 6),
            "max_cost_usd": self.budget.max_cost_usd,
            "elapsed_s": round(self.elapsed_s, 1),
            "max_wall_clock_s": self.budget.max_wall_clock_s,
        }


class ErrorSigner:
    """把失败输出压成一个稳定指纹。

    归一化掉的都是"每次都不一样但语义相同"的东西：绝对路径、行号列号、
    耗时、十六进制地址、UUID、ANSI 颜色。保留的是错误类型与消息主干。
    """

    def __init__(self, max_len: int = 180) -> None:
        self._max_len = max_len

    def normalize(self, text: str) -> str:
        if not text:
            return "empty"
        cleaned = _ANSI.sub("", text)
        cleaned = _UUID.sub("<uuid>", cleaned)
        cleaned = _HEX.sub("<hex>", cleaned)
        cleaned = _DURATION.sub("<dur>", cleaned)
        cleaned = _ABS_PATH.sub("<path>", cleaned)
        cleaned = _LINE_COL.sub("", cleaned)

        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        if not lines:
            return "empty"
        chosen = next((ln for ln in lines if _ERROR_HINT.search(ln)), lines[-1])
        chosen = re.sub(r"\s+", " ", chosen)
        return chosen[: self._max_len]

    def signature(self, stdout: str, stderr: str, exit_code: int | None) -> str:
        body = self.normalize(stderr) if stderr.strip() else self.normalize(stdout)
        return f"exit={exit_code}|{body}"

    def record(self, state: RunState, signature: str) -> int:
        """记一次失败，返回该签名累计出现次数。"""
        state.error_signatures[signature] = state.error_signatures.get(signature, 0) + 1
        return state.error_signatures[signature]


def args_digest(args: Any) -> str:
    canonical = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:12]


class LoopDetector:
    """最近 N 次工具调用里，同一个 (工具, 参数) 出现次数超阈值即判定原地打转。"""

    def __init__(self, window: int = 6, threshold: int = 3) -> None:
        self._window = window
        self._threshold = threshold
        self._calls: deque[str] = deque(maxlen=window)
        self._counter: Counter[str] = Counter()

    def observe(self, tool: str, digest: str) -> bool:
        key = f"{tool}:{digest}"
        if len(self._calls) == self._window:
            evicted = self._calls[0]
            self._counter[evicted] -= 1
            if self._counter[evicted] <= 0:
                del self._counter[evicted]
        self._calls.append(key)
        self._counter[key] += 1
        return self._counter[key] >= self._threshold

    def reset(self) -> None:
        self._calls.clear()
        self._counter.clear()


class StrategyEscalator:
    """同一错误重复出现时的动作阶梯。顺序是刻意的：先低成本，后高成本。

    0-1 次：换提示词再试（可能只是模型没看清）
    2 次  ：换工具路径（fs_edit 失败就换 fs_apply_diff）
    3 次  ：缩小范围（拆任务）
    4-5 次：回滚重来（git reset 到上一个绿点）
    >=6 次：向人求助（不再消耗预算）
    """

    ACTIONS: tuple[str, ...] = (
        "retry_with_hint",
        "switch_tool",
        "narrow_scope",
        "rollback",
        "ask_human",
    )

    def action_for(self, count: int) -> str:
        if count <= 1:
            return self.ACTIONS[0]
        if count == 2:
            return self.ACTIONS[1]
        if count == 3:
            return self.ACTIONS[2]
        if count <= 5:
            return self.ACTIONS[3]
        return self.ACTIONS[4]

    def should_escalate_to_human(self, count: int) -> bool:
        return self.action_for(count) == "ask_human"
