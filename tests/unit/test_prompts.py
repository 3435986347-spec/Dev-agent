from __future__ import annotations

from pathlib import Path

import pytest

from devagent.errors import ConfigError
from devagent.roles.registry import ROLES, RoleRegistry

REQUIRED_SECTIONS = ("## 职责", "## 禁止", "## 完成标准")


@pytest.mark.parametrize("role", sorted(ROLES))
def test_every_role_prompt_has_required_sections(
    role: str, prompts_dir: Path
) -> None:
    registry = RoleRegistry(prompts_dir)
    prompt = registry.system_prompt(role)
    for section in REQUIRED_SECTIONS:
        assert section in prompt, f"{role} 的提示词缺少 {section}"
    assert "工具使用" in prompt or "工具使用规则" in prompt


def test_shared_rules_are_appended(prompts_dir: Path) -> None:
    prompt = RoleRegistry(prompts_dir).system_prompt("coder")
    assert "fs_edit" in prompt          # 来自 shared/tool_rules.md
    assert "JSON 对象" in prompt         # 来自 shared/output_rules.md


def test_missing_prompt_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="提示词文件缺失"):
        RoleRegistry(tmp_path).system_prompt("coder")


def test_unknown_role_raises(prompts_dir: Path) -> None:
    with pytest.raises(ConfigError, match="未知角色"):
        RoleRegistry(prompts_dir).get("nonexistent")


def test_role_tool_whitelists_are_read_only_for_reviewer(prompts_dir: Path) -> None:
    registry = RoleRegistry(prompts_dir)
    reviewer = registry.get("reviewer")
    assert "fs_write" not in reviewer.allowed_tools
    assert "shell_exec" not in reviewer.allowed_tools
    coder = registry.get("coder")
    assert {"fs_write", "fs_edit"} <= coder.allowed_tools


def test_messages_have_system_and_user(prompts_dir: Path) -> None:
    messages = RoleRegistry(prompts_dir).messages("architect", "设计一个计算器")
    assert messages[0].role == "system"
    assert messages[1].role == "user"
    assert messages[1].content == "设计一个计算器"
