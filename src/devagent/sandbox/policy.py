"""策略引擎：在工具真正执行前做一次判断。

三种结果：
- `allow`：放行；
- `ask`：需要人工确认（非交互模式下按**拒绝**处理，并告诉模型原因）；
- `deny`：直接拒绝。

规则是数据（`policies/default.yaml`），不是代码。这样加一条禁令不用改 Python，
也不会因为"忘了在某个分支里判断"而漏掉。
"""

from __future__ import annotations

import re
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, Field

from devagent.errors import ConfigError

DEFAULT_POLICY_FILE = Path(__file__).resolve().parents[3] / "policies" / "default.yaml"


class Action(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


class Rule(BaseModel):
    id: str
    kind: Literal["command", "path_read", "path_write", "network", "package"]
    pattern: str = ""
    action: Action
    reason: str = ""


class PolicyConfig(BaseModel):
    defaults: dict[str, Action] = Field(default_factory=dict)
    network_allow_hosts: list[str] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "::1"]
    )
    rules: list[Rule] = Field(default_factory=list)


class PolicyDecision(BaseModel):
    action: Action
    rule_id: str = ""
    reason: str = ""

    @property
    def allowed(self) -> bool:
        return self.action is Action.ALLOW

    def message(self) -> str:
        if self.allowed:
            return "允许"
        prefix = "需要人工确认" if self.action is Action.ASK else "被策略拒绝"
        rule = f"[{self.rule_id}] " if self.rule_id else ""
        return f"{prefix}{rule}{self.reason}".strip()


class PolicyEngine:
    def __init__(self, config: PolicyConfig) -> None:
        self._config = config
        self._compiled: list[tuple[Rule, re.Pattern[str]]] = [
            (rule, re.compile(rule.pattern)) for rule in config.rules if rule.pattern
        ]

    # ------------------------------------------------------------------ #
    @classmethod
    def load(cls, path: Path | None = None) -> PolicyEngine:
        target = path or DEFAULT_POLICY_FILE
        if not target.exists():
            # 没有策略文件时用"只允许本地网络"的安全默认值，而不是全放行
            return cls(PolicyConfig(defaults={"network": Action.ASK}))
        try:
            raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
            config = PolicyConfig.model_validate(raw)
        except (yaml.YAMLError, ValueError) as exc:
            raise ConfigError(f"策略文件非法: {target}: {exc}") from exc
        return cls(config)

    def default_for(self, kind: str) -> Action:
        return self._config.defaults.get(kind, Action.ALLOW)

    # ------------------------------------------------------------------ #
    def check_command(self, command: str) -> PolicyDecision:
        return self._match("command", command)

    def check_path(self, relative: str, mode: Literal["read", "write"]) -> PolicyDecision:
        return self._match("path_read" if mode == "read" else "path_write", relative)

    def check_network(self, url: str) -> PolicyDecision:
        host = (urlparse(url).hostname or "").lower()
        if host and host in {h.lower() for h in self._config.network_allow_hosts}:
            return PolicyDecision(action=Action.ALLOW, rule_id="network-allowlist")
        return self._match("network", url)

    def check_package(self, manager: str, specs: list[str]) -> PolicyDecision:
        return self._match("package", " ".join([manager, *specs]))

    # ------------------------------------------------------------------ #
    def check_tool(self, tool: str, args: dict[str, Any]) -> PolicyDecision:
        """工具名 → 检查类型的映射。新增工具时必须在这里登记，否则默认放行。"""
        if tool == "shell_exec":
            return self.check_command(str(args.get("cmd", "")))
        if tool == "git":
            sub = str(args.get("sub", ""))
            extra = " ".join(str(item) for item in args.get("args", []) or [])
            return self.check_command(f"git {sub} {extra}".strip())
        if tool == "pkg":
            specs = [str(item) for item in args.get("specs", []) or []]
            return self.check_package(str(args.get("manager", "")), specs)
        if tool in {"fs_write", "fs_edit", "fs_apply_diff"}:
            return self.check_path(str(args.get("path", "")), "write")
        if tool in {"fs_read", "fs_list"}:
            return self.check_path(str(args.get("path", ".")), "read")
        if tool in {"http_request", "browser", "docs_search"}:
            return self.check_network(str(args.get("url", "")))
        return PolicyDecision(action=Action.ALLOW)

    # ------------------------------------------------------------------ #
    def _match(self, kind: str, subject: str) -> PolicyDecision:
        for rule, pattern in self._compiled:
            if rule.kind != kind:
                continue
            if pattern.search(subject):
                return PolicyDecision(action=rule.action, rule_id=rule.id, reason=rule.reason)
        return PolicyDecision(action=self.default_for(kind))

    def as_hook(self, *, interactive: bool = False) -> PolicyHookAdapter:
        return PolicyHookAdapter(self, interactive=interactive)


class PolicyHookAdapter:
    """把 PolicyEngine 适配成 ToolRegistry 需要的 `check(tool, args) -> str | None`。

    非交互模式下 `ask` 直接当拒绝：长任务不能卡在等人确认上。
    """

    def __init__(self, engine: PolicyEngine, *, interactive: bool = False) -> None:
        self._engine = engine
        self._interactive = interactive

    def check(self, tool: str, args: dict[str, Any]) -> str | None:
        decision = self._engine.check_tool(tool, args)
        if decision.action is Action.ALLOW:
            return None
        if decision.action is Action.ASK and not self._interactive:
            return f"{decision.message()}（非交互模式按拒绝处理）"
        if decision.action is Action.ASK:
            return f"{decision.message()}（交互确认尚未接入，暂按拒绝处理）"
        return decision.message()
