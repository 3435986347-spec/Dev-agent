"""语言配置模型：把"怎么初始化/装依赖/构建/测试/格式化"变成数据。

核心代码里不允许出现按语言名分支的判断（形如 `if language == "<某语言>"`）。
要支持新语言，加一份 YAML。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class Cmd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cmd: str
    timeout_s: int = 300
    env: dict[str, str] = Field(default_factory=dict)
    optional: bool = False


class BinarySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version_cmd: str = ""
    min_version: str | None = None
    install_hint: str = ""


class DevServerSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cmd: str
    # 0 = 自动分配空闲端口（推荐）。固定端口在并发评测时会互相踩。
    port: int = 0
    health_path: str = "/"
    # 冒烟请求路径：健康检查通过后再请求一次，确认"能返回内容"而不只是"端口开着"
    smoke_path: str = "/"
    # 把端口注入到哪个环境变量，命令里用 $PORT 引用
    port_env: str = "PORT"
    ready_regex: str | None = None
    startup_timeout_s: int = 90


class LanguageConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    display_name: str
    detect: list[str] = Field(default_factory=list)
    toolchain: list[BinarySpec] = Field(default_factory=list)
    package_manager: str | None = None
    init: Cmd | None = None
    install: Cmd | None = None
    build: Cmd | None = None
    run: Cmd | None = None
    test: Cmd | None = None
    lint: Cmd | None = None
    format: Cmd | None = None
    dev_server: DevServerSpec | None = None
    layout: dict[str, str] = Field(default_factory=dict)
    pitfalls: list[str] = Field(default_factory=list)
    verified: bool = False
    verified_at: str | None = None

    def command_for(self, suite: str) -> Cmd | None:
        return {
            "init": self.init,
            "install": self.install,
            "build": self.build,
            "run": self.run,
            "test": self.test,
            "lint": self.lint,
            "format": self.format,
        }.get(suite)
