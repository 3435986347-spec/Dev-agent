"""角色输出的结构化 schema。

这些模型同时承担三个职责：
1. 校验模型输出（Pydantic）；
2. 生成给模型的 JSON Schema（`model_json_schema()` → 净化后进 function.parameters）；
3. 作为文档（字段即契约）。

约束写得比"理想情况"更严一点：宁可让模型多试一次，也不要让下游拿到半成品。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- #
# 澄清
# --------------------------------------------------------------------------- #
class SpecDoc(Strict):
    goal: str = Field(description="一句话说清要做什么")
    scope_in: list[str] = Field(min_length=1, description="本次要实现的功能点")
    scope_out: list[str] = Field(default_factory=list, description="明确不做的部分")
    acceptance: list[str] = Field(min_length=1, description="可执行的验收标准")
    assumptions: list[str] = Field(default_factory=list, description="做了哪些假设")


class QuestionSpec(Strict):
    id: str
    text: str
    options: list[str] = Field(default_factory=list)


class ClarifyResult(Strict):
    questions: list[QuestionSpec] = Field(
        default_factory=list, max_length=3, description="只在会导致返工的关键歧义上提问，最多 3 个"
    )
    spec: SpecDoc


# --------------------------------------------------------------------------- #
# 设计
# --------------------------------------------------------------------------- #
class Stack(Strict):
    language: str
    framework: str = ""
    storage: str = ""
    frontend: str = ""
    notes: str = ""


class ModuleSpec(Strict):
    name: str
    responsibility: str
    files: list[str] = Field(min_length=1)


class InterfaceSpec(Strict):
    kind: Literal["http", "cli", "python", "db", "other"]
    spec: str


class TestPlanItem(Strict):
    level: Literal["unit", "integration", "e2e"]
    target: str
    cases: list[str] = Field(min_length=1)


class RiskItem(Strict):
    risk: str
    mitigation: str


class DesignDoc(Strict):
    stack: Stack
    modules: list[ModuleSpec] = Field(min_length=2)
    interfaces: list[InterfaceSpec] = Field(min_length=1)
    test_plan: list[TestPlanItem] = Field(min_length=1)
    risks: list[RiskItem] = Field(min_length=1)
    open_questions: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# 规划
# --------------------------------------------------------------------------- #
class ConstraintSpec(Strict):
    id: str = Field(description="C1、C2…，全计划唯一")
    text: str = Field(description="一条可判定的约束，尽量引用需求原文")
    source: str = Field(default="", description="来自需求/验收/系统约定的哪一句")


class PlanTaskSpec(Strict):
    id: str = Field(description="短 id，如 T1")
    title: str
    goal: str
    files: list[str] = Field(min_length=1)
    acceptance: str = Field(description="可执行的验收命令或断言")
    deps: list[str] = Field(default_factory=list)
    covers: list[str] = Field(
        default_factory=list, description="本任务负责满足哪些约束 id（C1…）"
    )


class PlanDoc(Strict):
    constraints: list[ConstraintSpec] = Field(
        default_factory=list,
        description="从需求逐条抽取的约束（不得改变既有签名/输出格式/不得改某些文件…）",
    )
    tasks: list[PlanTaskSpec] = Field(min_length=3)


# --------------------------------------------------------------------------- #
# 实现
# --------------------------------------------------------------------------- #
class EditOpSpec(Strict):
    old: str = Field(min_length=1)
    new: str
    replace_all: bool = False


class FilePatch(Strict):
    path: str = Field(description="相对工作区的路径")
    content: str | None = Field(default=None, description="新建文件时的完整内容")
    edits: list[EditOpSpec] | None = Field(
        default=None, description="修改已有文件时的精确补丁"
    )

    @model_validator(mode="after")
    def _at_least_one(self) -> FilePatch:
        """至少要给一种改法。

        早期版本要求"必须且只能提供一个"，但模型经常两个都填（content 写全文、
        edits 顺手也写一份），于是白白浪费一次重试。这里放宽为"至少一个"，
        真正的取舍交给落盘逻辑：文件已存在时优先用 edits，新建时用 content。
        """
        if self.content is None and not self.edits:
            raise ValueError("必须提供 content 或 edits 之一")
        return self


class PatchPlan(Strict):
    # 允许为空：勘察/验证类任务本来就不需要改文件。
    # 早先要求 min_length=1，模型面对"无需改动"的任务只能编一个空补丁，
    # 结果被校验拦住，连试几次后把整个 implement 阶段拖进 blocked。
    files: list[FilePatch] = Field(default_factory=list)
    notes: str = ""


# --------------------------------------------------------------------------- #
# 测试
# --------------------------------------------------------------------------- #
class TestFailureSpec(Strict):
    name: str
    command: str = ""
    exit_code: int | None = None
    output_tail: str = ""


class TestReport(Strict):
    verdict: Literal["pass", "fail"]
    commands: list[str] = Field(default_factory=list)
    failures: list[TestFailureSpec] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# 调试
# --------------------------------------------------------------------------- #
class RootCause(Strict):
    hypothesis: str = Field(description="根因假设，必须能被证据支持")
    evidence: list[str] = Field(min_length=1, description="支持该假设的具体观察")
    fix_plan: list[str] = Field(min_length=1, description="修复步骤，按顺序")
    confidence: float = Field(ge=0.0, le=1.0)


# --------------------------------------------------------------------------- #
# 审查
# --------------------------------------------------------------------------- #
class Finding(Strict):
    severity: Literal["blocker", "major", "minor", "nit"]
    file: str = ""
    line: int | None = None
    issue: str
    suggestion: str = ""


class ReviewReport(Strict):
    verdict: Literal["pass", "pass_with_nits", "fail"]
    summary: str
    findings: list[Finding] = Field(default_factory=list)

    @property
    def blockers(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "blocker"]


# --------------------------------------------------------------------------- #
# 交付
# --------------------------------------------------------------------------- #
class ReadmeDoc(Strict):
    title: str
    body: str = Field(description="Markdown 正文，必须包含安装、运行、测试三节")
