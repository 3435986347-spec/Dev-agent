"""沙箱抽象：所有"碰机器"的动作都必须经过这一层。

两个后端：
- `LocalSandbox`：受限子进程 + 临时 HOME + 资源限制。定位是**防手滑**。
- `DockerSandbox`：容器隔离 + 只读 rootfs + 默认无网络。定位是**防恶意**。

这个区别会写进 README 与验收报告，不含糊。本机没有 Docker，所以 M2 的
验收对象是 Local 后端，Docker 后端实现完整但标记 unverified。
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field


class ExecResult(BaseModel):
    exit_code: int = -1
    stdout: str = ""
    stderr: str = ""
    duration_ms: int = 0
    timed_out: bool = False
    truncated: bool = False
    killed_by: str | None = None

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out

    @property
    def combined(self) -> str:
        return f"{self.stdout}\n{self.stderr}".strip()


class FileEntry(BaseModel):
    path: str
    is_dir: bool = False
    size: int = 0


class SandboxInfo(BaseModel):
    backend: str
    available: bool
    detail: str = ""
    workspace: str = ""
    warnings: list[str] = Field(default_factory=list)


@runtime_checkable
class Sandbox(Protocol):
    backend: str

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def exec(
        self,
        cmd: str | list[str],
        *,
        cwd: str = ".",
        timeout_s: float = 120.0,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        network: str | None = None,
    ) -> ExecResult: ...

    def host_path(self, relative: str) -> Path: ...

    def info(self) -> SandboxInfo: ...


class SandboxError(RuntimeError):
    """沙箱无法启动或执行（不是命令本身失败）。"""
