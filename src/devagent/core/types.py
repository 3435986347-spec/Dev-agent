"""核心类型：阶段、预算、状态、工具结果、事件。

这一层只依赖 pydantic，不依赖 llm / tools / sandbox，避免循环导入。
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def utcnow() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------- #
# 阶段
# --------------------------------------------------------------------------- #


class Phase(StrEnum):
    CLARIFY = "clarify"
    DESIGN = "design"
    PLAN = "plan"
    IMPLEMENT = "implement"
    VERIFY = "verify"
    FIX = "fix"
    REVIEW = "review"
    DELIVER = "deliver"
    DONE = "done"
    FAILED = "failed"
    BLOCKED = "blocked"


TERMINAL_PHASES: frozenset[Phase] = frozenset({Phase.DONE, Phase.FAILED, Phase.BLOCKED})

PHASE_ORDER: tuple[Phase, ...] = (
    Phase.CLARIFY,
    Phase.DESIGN,
    Phase.PLAN,
    Phase.IMPLEMENT,
    Phase.VERIFY,
    Phase.FIX,
    Phase.REVIEW,
    Phase.DELIVER,
)


class RunMode(StrEnum):
    REAL = "real"
    DRY_RUN = "dry-run"


# --------------------------------------------------------------------------- #
# 计量与预算
# --------------------------------------------------------------------------- #


class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    # 推理模型（如 deepseek-flash）的思考 token，已包含在 completion_tokens 里
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    calls: int = 0
    # 只要有任一次调用的模型没有价目，整体成本就不可信，报告里必须说明
    cost_known: bool = True

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def add(self, other: Usage) -> None:
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.cached_tokens += other.cached_tokens
        self.reasoning_tokens += other.reasoning_tokens
        self.cost_usd = round(self.cost_usd + other.cost_usd, 6)
        self.calls += other.calls
        self.cost_known = self.cost_known and other.cost_known


class Budget(BaseModel):
    max_steps: int = 120
    max_tokens: int = 1_500_000
    max_wall_clock_s: int = 3600
    max_cost_usd: float = 3.0
    max_consecutive_failures: int = 4
    max_phase_retries: int = 3
    max_fix_rounds: int = 3
    max_llm_attempts: int = 3


# --------------------------------------------------------------------------- #
# 计划与问题
# --------------------------------------------------------------------------- #


class Question(BaseModel):
    id: str
    text: str
    options: list[str] = Field(default_factory=list)
    answered: bool = False
    answer: str | None = None
    converted_to_assumption: bool = False


class PlanTask(BaseModel):
    id: str
    title: str
    goal: str
    files: list[str] = Field(default_factory=list)
    acceptance: str
    deps: list[str] = Field(default_factory=list)
    # 本任务负责满足的约束 id（来自 plan 阶段的约束清单）
    covers: list[str] = Field(default_factory=list)
    status: Literal["pending", "in_progress", "done", "failed"] = "pending"


# --------------------------------------------------------------------------- #
# 工具结果
# --------------------------------------------------------------------------- #


class ToolCode(StrEnum):
    OK = "OK"
    TIMEOUT = "TIMEOUT"
    DENIED = "DENIED"
    INVALID_ARGS = "INVALID_ARGS"
    NOT_FOUND = "NOT_FOUND"
    POLICY_BLOCKED = "POLICY_BLOCKED"
    SANDBOX_ERROR = "SANDBOX_ERROR"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    TRUNCATED = "TRUNCATED"
    AMBIGUOUS_MATCH = "AMBIGUOUS_MATCH"
    SIMULATED = "SIMULATED"
    INTERNAL = "INTERNAL"


class Danger(StrEnum):
    SAFE = "safe"
    WRITE = "write"
    EXEC = "exec"
    NETWORK = "network"
    DESTRUCTIVE = "destructive"


class ToolResult(BaseModel):
    """工具的统一返回结构。

    `summary` 必填：它是给模型看的一行结论，避免模型去解析几千行 stdout。
    `simulated=True` 表示这是 dry-run 下的模拟结果，绝不能当成真实执行。
    """

    model_config = ConfigDict(extra="forbid")

    ok: bool
    code: ToolCode = ToolCode.OK
    summary: str
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    duration_ms: int = 0
    truncated: bool = False
    artifacts: list[str] = Field(default_factory=list)
    simulated: bool = False


# --------------------------------------------------------------------------- #
# 阶段守卫
# --------------------------------------------------------------------------- #


class GuardResult(BaseModel):
    ok: bool
    reason: str = ""
    hint: str = ""


class PhaseOutcome(BaseModel):
    next_phase: Phase
    summary: str
    artifacts: list[str] = Field(default_factory=list)
    # 本阶段是否取得了实质进展。progress=False 且未达完成标准时，才计入失败重试。
    progress: bool = True


# --------------------------------------------------------------------------- #
# 事件
# --------------------------------------------------------------------------- #


class EventKind(StrEnum):
    RUN_STARTED = "run_started"
    RUN_RESUMED = "run_resumed"
    PHASE_ENTERED = "phase_entered"
    PHASE_EXITED = "phase_exited"
    PHASE_BLOCKED = "phase_blocked"
    LLM_CALL = "llm_call"
    LLM_RESPONSE = "llm_response"
    LLM_DEGRADED = "llm_degraded"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    DECISION = "decision"
    STRATEGY_SWITCH = "strategy_switch"
    CHECKPOINT = "checkpoint"
    HUMAN_QUESTION = "human_question"
    HUMAN_ANSWER = "human_answer"
    ERROR = "error"
    RUN_FINISHED = "run_finished"


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seq: int
    ts: datetime
    run_id: str
    kind: EventKind
    phase: Phase
    step: int
    payload: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# 运行状态
# --------------------------------------------------------------------------- #


class RunState(BaseModel):
    """完整运行状态。它是可序列化的事实，不是内存里的临时对象。"""

    run_id: str
    requirement: str
    mode: RunMode = RunMode.REAL
    phase: Phase = Phase.CLARIFY
    step: int = 0
    budget: Budget = Field(default_factory=Budget)
    usage: Usage = Field(default_factory=Usage)
    language: str | None = None
    plan: list[PlanTask] = Field(default_factory=list)
    open_questions: list[Question] = Field(default_factory=list)
    failure_streak: int = 0
    phase_retries: dict[str, int] = Field(default_factory=dict)
    error_signatures: dict[str, int] = Field(default_factory=dict)
    fix_round: int = 0
    deps_installed: bool = False
    model: str | None = None
    green_commit: str | None = None
    # 任务声明的受保护路径（文件或目录，相对工作区）与它们在建仓时的 sha256。
    # 交付前、评测时都会重算并比对：改内容、删文件、**新增文件**都算违规。
    protected_paths: list[str] = Field(default_factory=list)
    # 任务级 dev_server 覆盖（启动命令、健康路径等）
    dev_server: dict[str, object] | None = None
    protected_hashes: dict[str, str] = Field(default_factory=dict)
    # 预置工作区的基线提交：受保护文件被改动时，从这里精确回滚
    baseline_commit: str | None = None
    review_rounds: int = 0
    last_fix: FixRecord | None = None
    dod: dict[str, bool | None] = Field(default_factory=dict)
    workspace_fingerprint: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    last_error: str | None = None
    # 回滚后给下一轮实现的策略提示（"上次方向错了，换思路"）
    strategy_note: str | None = None
    notes: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_fields(cls, data: Any) -> Any:
        """兼容旧 state.json 里的 test_hashes 字段名。"""
        if isinstance(data, dict) and "test_hashes" in data:
            merged = dict(data)
            merged.setdefault("protected_hashes", merged.get("test_hashes") or {})
            merged.pop("test_hashes", None)
            return merged
        return data

    @property
    def is_terminal(self) -> bool:
        return self.phase in TERMINAL_PHASES

    def pending_tasks(self) -> list[PlanTask]:
        return [t for t in self.plan if t.status != "done"]


class FixRecord(BaseModel):
    """一次修复尝试。只有被 VerifyPhase 验证通过后才会写成经验。"""

    signature: str
    hypothesis: str
    fix_plan: list[str] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)
    verified: bool = False
    verify_evidence: str = ""


class Failure(BaseModel):
    """一次验证失败的归一化描述，用于去重与策略升级。"""

    name: str
    command: str = ""
    exit_code: int | None = None
    signature: str
    output_tail: str = ""
