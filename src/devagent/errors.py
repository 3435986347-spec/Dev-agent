"""DevAgent 异常体系。

约定：所有可预期的失败都抛这里的子类，不允许裸 `Exception` 穿透到 CLI。
CLI 层只负责把异常映射成退出码与人类可读信息。
"""

from __future__ import annotations


class DevAgentError(Exception):
    """所有 DevAgent 异常的基类。"""


class ConfigError(DevAgentError):
    """配置缺失或非法（密钥、base_url、模型名、语言配置）。"""


class StateError(DevAgentError):
    """状态文件损坏、事件流不连续、无法恢复。"""


class WorkspaceMismatchError(StateError):
    """恢复时工作区指纹与记录不一致。"""


class BudgetExceededError(DevAgentError):
    """预算耗尽。`kind` 取值：steps / tokens / cost / wall_clock。"""

    def __init__(self, kind: str, limit: float, used: float) -> None:
        self.kind = kind
        self.limit = limit
        self.used = used
        super().__init__(f"预算耗尽: {kind} 已用 {used:.2f} / 上限 {limit:.2f}")


class PolicyDeniedError(DevAgentError):
    """策略引擎拒绝该操作。"""

    def __init__(self, rule_id: str, reason: str) -> None:
        self.rule_id = rule_id
        self.reason = reason
        super().__init__(f"策略拒绝 [{rule_id}]: {reason}")


class ProviderError(DevAgentError):
    """LLM 调用失败。`retryable` 决定是否重试。"""

    retryable: bool = False


class TransientProviderError(ProviderError):
    """429 / 5xx / 超时 / 连接中断，可重试。"""

    retryable = True


class AuthError(ProviderError):
    """401 / 403，密钥无效或无权限。重试无意义。"""


class BadRequestError(ProviderError):
    """400，请求本身有问题（模型名错、schema 非法）。"""


class StructuredOutputError(DevAgentError):
    """结构化输出在 N 次降级与重试后仍不合法。"""


class ToolError(DevAgentError):
    """工具执行失败。"""


class PathEscapeError(ToolError):
    """路径逃出工作区。这是安全边界，必须拒绝而不是纠正。"""


class AmbiguousMatchError(ToolError):
    """精确补丁的 old_string 匹配到 0 处或多处。"""
