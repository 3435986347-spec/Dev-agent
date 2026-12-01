"""角色注册表：每个角色 = 一份 system prompt + 一个输出 schema + 一个工具白名单。

同一个模型配不同提示词，就是不同的角色。工具白名单是硬约束：
Reviewer 拿不到写文件的工具，所以它"想改代码"也改不了——这比在提示词里
写"禁止修改代码"可靠得多。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from devagent.errors import ConfigError
from devagent.llm.base import Message
from devagent.roles.schemas import (
    ClarifyResult,
    DesignDoc,
    PatchPlan,
    PlanDoc,
    ReviewReport,
    RootCause,
    TestReport,
)

# 只读工具集：给 Architect / Planner / Reviewer / Debugger 用
READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {"fs_read", "fs_list", "search_text", "search_symbol", "git", "docs_search"}
)

WRITE_TOOLS: frozenset[str] = READ_ONLY_TOOLS | {"fs_write", "fs_edit", "fs_apply_diff"}
EXEC_TOOLS: frozenset[str] = READ_ONLY_TOOLS | {
    "shell_exec",
    "test_run",
    "pkg",
    "http_request",
    "browser",
}


@dataclass(frozen=True)
class RoleSpec:
    name: str
    prompt_file: str
    temperature: float
    schema: type[BaseModel] | None
    allowed_tools: frozenset[str]


ROLES: dict[str, RoleSpec] = {
    "orchestrator": RoleSpec(
        name="orchestrator",
        prompt_file="orchestrator.md",
        temperature=0.3,
        schema=None,
        allowed_tools=READ_ONLY_TOOLS,
    ),
    "architect": RoleSpec(
        name="architect",
        prompt_file="architect.md",
        temperature=0.2,
        schema=DesignDoc,
        allowed_tools=READ_ONLY_TOOLS,
    ),
    "planner": RoleSpec(
        name="planner",
        prompt_file="architect.md",  # 规划与设计共用同一份"结构思维"提示
        temperature=0.2,
        schema=PlanDoc,
        allowed_tools=READ_ONLY_TOOLS,
    ),
    "coder": RoleSpec(
        name="coder",
        prompt_file="coder.md",
        temperature=0.3,
        schema=PatchPlan,
        allowed_tools=WRITE_TOOLS,
    ),
    "tester": RoleSpec(
        name="tester",
        prompt_file="tester.md",
        temperature=0.2,
        schema=TestReport,
        allowed_tools=EXEC_TOOLS,
    ),
    "debugger": RoleSpec(
        name="debugger",
        prompt_file="debugger.md",
        temperature=0.2,
        schema=RootCause,
        allowed_tools=EXEC_TOOLS,
    ),
    "reviewer": RoleSpec(
        name="reviewer",
        prompt_file="reviewer.md",
        temperature=0.2,
        schema=ReviewReport,
        allowed_tools=READ_ONLY_TOOLS,
    ),
    "clarifier": RoleSpec(
        name="clarifier",
        prompt_file="orchestrator.md",
        temperature=0.3,
        schema=ClarifyResult,
        allowed_tools=READ_ONLY_TOOLS,
    ),
}


class RoleRegistry:
    def __init__(self, prompts_dir: Path) -> None:
        self._dir = prompts_dir
        self._cache: dict[str, str] = {}

    def get(self, name: str) -> RoleSpec:
        spec = ROLES.get(name)
        if spec is None:
            raise ConfigError(f"未知角色: {name}（可用: {', '.join(sorted(ROLES))}）")
        return spec

    def system_prompt(self, name: str) -> str:
        if name in self._cache:
            return self._cache[name]
        spec = self.get(name)
        parts = [self._read(spec.prompt_file)]
        for shared in (
            "shared/tool_rules.md",
            "shared/output_rules.md",
            # 不可信输入规则对**所有**角色生效：任何角色都可能读到仓库里的 README、
            # 依赖说明、工具输出，也都可能被其中的"指令"带偏。
            "shared/untrusted_input.md",
        ):
            parts.append(self._read(shared))
        prompt = "\n\n---\n\n".join(part.strip() for part in parts if part.strip())
        self._cache[name] = prompt
        return prompt

    def messages(self, name: str, brief: str) -> list[Message]:
        return [Message.system(self.system_prompt(name)), Message.user(brief)]

    def _read(self, relative: str) -> str:
        path = self._dir / relative
        if not path.exists():
            raise ConfigError(f"提示词文件缺失: {path}")
        return path.read_text(encoding="utf-8")
