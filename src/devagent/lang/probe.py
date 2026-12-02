"""工具链探测：语言配置里声明的二进制是否真的可用、版本是否达标。

为什么需要这个：`verified: true` 是"我在这台机器上真的跑通过"的承诺。
探测只证明"命令存在且版本够"，不证明"整条链路能跑通"——后者只能靠实跑。
两者在报告里分开写，不含糊。
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from devagent.lang.models import BinarySpec, LanguageConfig
from devagent.sandbox.limits import build_env, toolchain_path

_VERSION = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?")
_PROBE_TIMEOUT_S = 10.0


class ToolchainStatus(BaseModel):
    name: str
    found: bool
    path: str | None = None
    version: str | None = None
    meets_min: bool | None = None
    install_hint: str = ""
    detail: str = ""


class LanguageStatus(BaseModel):
    id: str
    display_name: str
    verified: bool
    ready: bool
    toolchains: list[ToolchainStatus] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


@dataclass
class ProbeCache:
    """同一个进程里只探测一次，`languages list --verify` 会探 11 门语言。"""

    results: dict[str, ToolchainStatus] = field(default_factory=dict)


def _parse_version(text: str) -> tuple[int, ...] | None:
    match = _VERSION.search(text)
    if not match:
        return None
    return tuple(int(part) for part in match.groups() if part is not None)


def _version_at_least(actual: tuple[int, ...], minimum: str) -> bool:
    required = _parse_version(minimum)
    if required is None:
        return True
    # 补零对齐后逐位比较，避免 (17,) < (17, 0, 1) 这类误判
    width = max(len(actual), len(required))
    left = actual + (0,) * (width - len(actual))
    right = required + (0,) * (width - len(required))
    return left >= right


async def probe_binary(
    spec: BinarySpec, cache: ProbeCache | None = None
) -> ToolchainStatus:
    if cache is not None and spec.name in cache.results:
        return cache.results[spec.name]

    # 用与子进程相同的 PATH 查找：否则会出现"which 找不到、沙箱里其实能跑"
    search_path = toolchain_path(os.environ.get("PATH"))
    path = shutil.which(spec.name, path=search_path)
    if path is None:
        status = ToolchainStatus(
            name=spec.name,
            found=False,
            meets_min=False,
            install_hint=spec.install_hint,
            detail="命令不存在",
        )
        if cache is not None:
            cache.results[spec.name] = status
        return status

    version_text = ""
    detail = ""
    exit_code = 0
    if spec.version_cmd:
        # 关键：用**与沙箱完全相同**的环境探测（同样的白名单、同样的隔离 HOME）。
        # 早期版本直接继承父进程环境，于是出现"探测说可用、沙箱里跑不了"：
        # rustup 的 shim 在，但隔离 HOME 里没有 default toolchain（实测踩到）。
        with tempfile.TemporaryDirectory(prefix="devagent-probe-") as scratch:
            env = build_env(home=scratch, tmpdir=scratch)
            try:
                process = await asyncio.create_subprocess_exec(
                    *spec.version_cmd.split(),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=env,
                )
                stdout, _ = await asyncio.wait_for(
                    process.communicate(), _PROBE_TIMEOUT_S
                )
                version_text = stdout.decode("utf-8", errors="replace").strip()
                exit_code = process.returncode or 0
            except (TimeoutError, OSError) as exc:
                detail = f"版本命令失败: {exc}"
                exit_code = -1

    if exit_code != 0:
        # 命令存在但跑不起来（缺运行时、缺默认工具链、动态库缺失……）：
        # 一律按"不可用"处理，而不是"存在即就绪"。
        status = ToolchainStatus(
            name=spec.name,
            found=False,
            path=path,
            meets_min=False,
            install_hint=spec.install_hint,
            detail=f"命令存在但执行失败（exit={exit_code}）: {version_text[:160]}",
        )
        if cache is not None:
            cache.results[spec.name] = status
        return status

    parsed = _parse_version(version_text) if version_text else None
    meets: bool | None = None
    if spec.min_version:
        meets = parsed is not None and _version_at_least(parsed, spec.min_version)
        if not meets and parsed is None:
            detail = detail or "无法解析版本"

    status = ToolchainStatus(
        name=spec.name,
        found=True,
        path=path,
        version=".".join(str(part) for part in parsed) if parsed else version_text[:40] or None,
        meets_min=meets,
        install_hint=spec.install_hint,
        detail=detail,
    )
    if cache is not None:
        cache.results[spec.name] = status
    return status


async def probe_language(
    config: LanguageConfig, cache: ProbeCache | None = None
) -> LanguageStatus:
    toolchains = [await probe_binary(spec, cache) for spec in config.toolchain]
    missing = [
        item.name
        for item in toolchains
        if not item.found or item.meets_min is False
    ]
    notes: list[str] = []
    if not config.toolchain:
        notes.append("该语言未声明工具链，无法探测")
    if config.verified:
        notes.append("配置标注为已实跑验证")
    else:
        notes.append("配置未实跑验证（命令模板未在真项目上跑过）")

    return LanguageStatus(
        id=config.id,
        display_name=config.display_name,
        verified=config.verified,
        ready=not missing,
        toolchains=toolchains,
        missing=missing,
        notes=notes,
    )


async def probe_all(configs: list[LanguageConfig]) -> list[LanguageStatus]:
    cache = ProbeCache()
    return [await probe_language(config, cache) for config in configs]
