"""沙箱诊断：给 `devagent doctor` 提供一份"为什么用不了"的完整证据。

单独成模块的理由：`doctor` 需要在**不启动任何后端**的前提下回答问题，
而 `SeatbeltSandbox.start()` 会抛异常。这里只做探测，不创建沙箱。
"""

from __future__ import annotations

import asyncio
import os
import platform
from dataclasses import dataclass, field

from devagent.sandbox.backends import (
    BACKEND_CAPABILITIES,
    CAPABILITY_LABELS,
    BackendRecord,
    backend_status_label,
    load_records,
)


@dataclass
class BackendDiagnosis:
    name: str
    available: bool
    detail: str
    status: str
    capabilities: list[str] = field(default_factory=list)
    covered: list[str] = field(default_factory=list)


@dataclass
class Diagnostics:
    platform: str
    sandbox_exec: bool
    nested_suspected: bool
    nesting_detail: str
    versions: dict[str, str]
    backends: list[BackendDiagnosis]

    def render(self) -> list[str]:
        lines = [
            f"  平台：{self.platform}",
            f"  sandbox-exec：{'存在' if self.sandbox_exec else '不存在'}（/usr/bin/sandbox-exec）",
            f"  嵌套沙箱探测：{self.nesting_detail}",
        ]
        if self.nested_suspected:
            lines.append(
                "    → 这是**推断**：macOS 不允许沙箱嵌套；请在 Terminal.app（未被外层沙箱包裹）"
                "中运行 scripts/terminal_selfcheck.sh 复核"
            )
        for key in ("srt", "srt_version", "node"):
            if key in self.versions:
                lines.append(f"  {key}：{self.versions[key]}")
        lines.append("")
        for item in self.backends:
            caps = (
                "、".join(CAPABILITY_LABELS.get(cap, cap) for cap in item.capabilities)
                or "无隔离"
            )
            covered = "、".join(CAPABILITY_LABELS.get(cap, cap) for cap in item.covered) or "无"
            lines.append(
                f"  {item.name:<9} 可用={'是' if item.available else '否':<2} "
                f"{item.status:<18} 声明={caps}；已覆盖={covered}"
            )
            lines.append(f"            {item.detail[:110]}")
        return lines


async def collect(records: dict[str, BackendRecord] | None = None) -> Diagnostics:
    from devagent.sandbox.docker import DockerSandbox
    from devagent.sandbox.seatbelt import SeatbeltSandbox, probe_nesting, tool_versions

    records = load_records() if records is None else records
    nesting = await probe_nesting()
    versions = tool_versions()
    has_exec = await asyncio.to_thread(os.path.exists, "/usr/bin/sandbox-exec")
    versions["sandbox_exec"] = "存在" if has_exec else "不存在"

    backends: list[BackendDiagnosis] = []
    for name in ("seatbelt", "docker", "local"):
        record = records.get(name)
        if name == "local":
            available, detail = True, "受限子进程 + 临时 HOME（防手滑）"
        elif name == "seatbelt":
            available, detail = await SeatbeltSandbox.probe()
        else:
            available, detail = await DockerSandbox.probe()
        backends.append(
            BackendDiagnosis(
                name=name,
                available=available,
                detail=detail,
                status=backend_status_label(record),
                capabilities=list(BACKEND_CAPABILITIES.get(name, ())),
                covered=list(record.covered) if record else [],
            )
        )

    return Diagnostics(
        platform=f"{platform.system()} {platform.release()} / {platform.machine()}",
        sandbox_exec=has_exec,
        nested_suspected=nesting.nested_suspected,
        nesting_detail=nesting.detail,
        versions=versions,
        backends=backends,
    )


__all__ = ["BackendDiagnosis", "Diagnostics", "collect"]
