"""命令行入口。

退出码约定（脚本与 CI 依赖它，不要随意改）：
    0  成功（done）
    2  需要人工（blocked）
    3  失败（failed）
    1  参数/配置错误
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from devagent import __version__
from devagent.core.bootstrap import (
    DEFAULT_PROMPTS_DIR,
    build_tools,
    create_run,
    detect_language,
    resume_run,
)
from devagent.core.events import EventStore, read_events
from devagent.core.machine import StateMachine
from devagent.core.phases import build_handlers
from devagent.core.state import StateStore, list_runs
from devagent.core.types import Budget, Phase, RunMode, RunState
from devagent.errors import DevAgentError
from devagent.logging_setup import configure_logging
from devagent.sandbox.base import ExecResult
from devagent.sandbox.docker import DockerSandbox
from devagent.sandbox.local import LocalSandbox
from devagent.sandbox.policy import PolicyEngine
from devagent.tools.base import ToolContext

app = typer.Typer(add_completion=False, help="DevAgent：从自然语言需求到可运行项目")
console = Console()

EXIT_CODES: dict[Phase, int] = {Phase.DONE: 0, Phase.BLOCKED: 2, Phase.FAILED: 3}


def _parse_phase(value: str | None) -> Phase | None:
    if value is None:
        return None
    try:
        return Phase(value)
    except ValueError as exc:
        raise typer.BadParameter(f"未知阶段: {value}") from exc


def _print_summary(state: RunState) -> None:
    table = Table(title=f"run {state.run_id}", show_header=False, box=None)
    table.add_row("状态", f"[bold]{state.phase.value}[/bold]")
    table.add_row("模式", state.mode.value)
    table.add_row("步数", str(state.step))
    tokens = (
        f"{state.usage.total_tokens}"
        f"（prompt {state.usage.prompt_tokens} / completion {state.usage.completion_tokens}）"
    )
    table.add_row("tokens", tokens)
    table.add_row("成本", f"${state.usage.cost_usd:.6f}")
    table.add_row("LLM 调用", str(state.usage.calls))
    table.add_row("修复轮次", f"{state.fix_round}/{state.budget.max_fix_rounds}")
    if state.dod:
        dod = "  ".join(
            f"{key}={'通过' if value is True else '未通过' if value is False else '未验证'}"
            for key, value in state.dod.items()
        )
        table.add_row("DoD", dod)
    if state.last_error:
        table.add_row("最后错误", state.last_error[:200])
    console.print(table)


async def _execute(
    *,
    requirement: str | None,
    task: object | None = None,
    run_id: str | None,
    resume: bool,
    runs_root: Path,
    provider: str,
    dry_run: bool,
    budget: Budget,
    stop_after: Phase | None,
    interactive: bool,
    force: bool,
    prompts_dir: Path,
    sandbox_backend: str | None = None,
    allow_local_run: bool = False,
) -> RunState:
    mode = RunMode.DRY_RUN if dry_run else RunMode.REAL
    asker = (lambda question: typer.prompt(question)) if interactive else None

    if resume:
        assert run_id is not None
        ctx, state = await resume_run(
            run_id=run_id,
            runs_root=runs_root,
            provider_kind=provider,
            prompts_dir=prompts_dir,
            interactive=interactive,
            asker=asker,
            force=force,
            sandbox_backend=sandbox_backend,
            allow_local_run=allow_local_run,
        )
    else:
        assert requirement is not None
        ctx, state = await create_run(
            requirement=requirement,
            runs_root=runs_root,
            provider_kind=provider,
            mode=mode,
            budget=budget,
            prompts_dir=prompts_dir,
            interactive=interactive,
            asker=asker,
            task=task,  # type: ignore[arg-type]
            sandbox_backend=sandbox_backend,
            allow_local_run=allow_local_run,
        )

    machine = StateMachine(
        ctx,
        build_handlers(ctx),
        max_phase_retries=state.budget.max_phase_retries,
        stop_after=stop_after,
    )
    try:
        return await machine.run(state)
    finally:
        await ctx.aclose()


@app.callback()
def _bootstrap_config() -> None:
    """加载 `~/.config/devagent/env`（工作区之外，权限 0600）。

    进程环境变量优先，不会被文件覆盖——CI 里直接 export 仍然有效。
    """
    from devagent.config.secrets import apply_env_file

    apply_env_file()


@app.command()
def run(
    requirement: str = typer.Argument(None, help="自然语言需求（或改用 --task）"),
    task: Path | None = typer.Option(None, "--task", help="任务文件（evals/tasks/*.yaml）"),
    provider: str = typer.Option("mock", help="mock / deepseek / openai / replay"),
    dry_run: bool = typer.Option(
        True, "--dry-run/--no-dry-run", help="dry-run 用模拟工具；真实执行需要沙箱（M2）"
    ),
    max_steps: int = typer.Option(120, help="最大步数"),
    budget_cost: float = typer.Option(3.0, help="成本上限（美元）"),
    max_tokens: int = typer.Option(1_500_000, help="token 上限"),
    stop_after: str | None = typer.Option(None, help="在该阶段完成后停下（便于演示中断恢复）"),
    runs_dir: Path = typer.Option(Path("runs"), help="运行产物目录"),
    interactive: bool = typer.Option(False, "--interactive", help="澄清阶段向用户提问"),
    sandbox_backend: str | None = typer.Option(
        None, "--sandbox", help="沙箱后端：seatbelt / docker / local（默认选已验证的最强后端）"
    ),
    allow_local: bool = typer.Option(
        False, "--allow-local", help="允许在 local 后端上真实执行（等价 DEVAGENT_ALLOW_LOCAL=1）"
    ),
    log_level: str = typer.Option("WARNING", help="日志级别"),
) -> None:
    """启动一次新的开发任务。"""
    configure_logging(log_level)

    from devagent.core.tasks import load_task

    spec = None
    if task is not None:
        try:
            spec = load_task(task)
        except DevAgentError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1) from exc
        requirement = spec.requirement
        console.print(f"[dim]任务文件：{spec.id}（预置 {len(spec.workspace)} 个文件）[/dim]")
    elif not requirement:
        console.print("[red]必须给出需求文本，或用 --task 指定任务文件[/red]")
        raise typer.Exit(code=1)

    budget = Budget(max_steps=max_steps, max_cost_usd=budget_cost, max_tokens=max_tokens)
    try:
        state = asyncio.run(
            _execute(
                requirement=requirement,
                task=spec,
                run_id=None,
                resume=False,
                runs_root=runs_dir,
                provider=provider,
                dry_run=dry_run,
                budget=budget,
                stop_after=_parse_phase(stop_after),
                interactive=interactive,
                force=False,
                prompts_dir=DEFAULT_PROMPTS_DIR,
                sandbox_backend=sandbox_backend,
                allow_local_run=allow_local,
            )
        )
    except DevAgentError as exc:
        console.print(f"[red]启动失败：{exc}[/red]")
        raise typer.Exit(code=1) from exc

    _print_summary(state)
    console.print(f"产物目录：{runs_dir / state.run_id}")
    raise typer.Exit(code=EXIT_CODES.get(state.phase, 3))


@app.command()
def resume(
    run_id: str = typer.Argument(..., help="要恢复的 run id"),
    provider: str = typer.Option("mock", help="mock / deepseek / openai / replay"),
    dry_run: bool = typer.Option(True, "--dry-run/--no-dry-run"),
    stop_after: str | None = typer.Option(None),
    runs_dir: Path = typer.Option(Path("runs")),
    interactive: bool = typer.Option(False, "--interactive"),
    force: bool = typer.Option(False, "--force", help="工作区指纹不一致时仍继续"),
    sandbox_backend: str | None = typer.Option(None, "--sandbox"),
    allow_local: bool = typer.Option(False, "--allow-local"),
    log_level: str = typer.Option("WARNING"),
) -> None:
    """从中断处恢复一次运行。"""
    configure_logging(log_level)
    try:
        state = asyncio.run(
            _execute(
                requirement=None,
                task=None,
                run_id=run_id,
                resume=True,
                runs_root=runs_dir,
                provider=provider,
                dry_run=dry_run,
                budget=Budget(),
                stop_after=_parse_phase(stop_after),
                interactive=interactive,
                force=force,
                prompts_dir=DEFAULT_PROMPTS_DIR,
                sandbox_backend=sandbox_backend,
                allow_local_run=allow_local,
            )
        )
    except DevAgentError as exc:
        console.print(f"[red]恢复失败：{exc}[/red]")
        raise typer.Exit(code=1) from exc

    _print_summary(state)
    raise typer.Exit(code=EXIT_CODES.get(state.phase, 3))


@app.command()
def status(
    run_id: str = typer.Argument(...),
    runs_dir: Path = typer.Option(Path("runs")),
) -> None:
    """查看某次运行的状态。"""
    try:
        state = StateStore(runs_dir, run_id).load()
    except DevAgentError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    _print_summary(state)

    artifacts = sorted(p.name for p in (runs_dir / run_id / "artifacts").glob("*"))
    if artifacts:
        console.print("\n[bold]产物[/bold]：" + "、".join(artifacts))


@app.command()
def replay(
    run_id: str = typer.Argument(...),
    runs_dir: Path = typer.Option(Path("runs")),
    tail: int = typer.Option(0, help="只看最后 N 条"),
    as_json: bool = typer.Option(False, "--json", help="输出原始 JSON 行"),
) -> None:
    """按序号回放事件流（只读，不重新调模型）。"""
    path = runs_dir / run_id / "events.jsonl"
    if not path.exists():
        console.print(f"[red]找不到事件流：{path}[/red]")
        raise typer.Exit(code=1)

    events = read_events(path)
    if tail:
        events = events[-tail:]
    if as_json:
        for event in events:
            console.print(event.model_dump_json())
        return

    table = Table("seq", "phase", "step", "kind", "摘要")
    for event in events:
        payload = event.payload
        summary = (
            payload.get("summary")
            or payload.get("decision")
            or payload.get("tool")
            or payload.get("error")
            or payload.get("reason")
            or ""
        )
        table.add_row(
            str(event.seq), event.phase.value, str(event.step), event.kind.value, str(summary)[:80]
        )
    console.print(table)


@app.command("list")
def list_command(runs_dir: Path = typer.Option(Path("runs"))) -> None:
    """列出所有运行。"""
    runs = list_runs(runs_dir)
    if not runs:
        console.print("暂无运行记录")
        return
    table = Table("run_id", "phase", "steps", "tokens")
    for run_id in runs:
        try:
            state = StateStore(runs_dir, run_id).load()
        except DevAgentError:
            continue
        table.add_row(run_id, state.phase.value, str(state.step), str(state.usage.total_tokens))
    console.print(table)


@app.command()
def version() -> None:
    """打印版本。"""
    console.print(json.dumps({"devagent": __version__}))


# --------------------------------------------------------------------------- #
# 沙箱与工具：手工验证用（也是 M2 验收命令的入口）
# --------------------------------------------------------------------------- #
sandbox_app = typer.Typer(help="沙箱探测与手工执行")
app.add_typer(sandbox_app, name="sandbox")


@sandbox_app.command("doctor")
def sandbox_doctor(
    workspace: Path = typer.Option(Path("."), "--workspace", help="工作区目录"),
) -> None:
    """探测可用的沙箱后端，并如实报告限制。"""
    resolved = workspace.resolve()
    local = LocalSandbox(resolved, run_id="doctor")
    local_info = local.info()

    table = Table("backend", "可用", "详情")
    table.add_row("local", "是", local_info.detail)
    for name in ("seatbelt", "docker"):
        ok, detail = _probe_backend(name)
        table.add_row(name, "是" if ok else "否", detail)
    console.print(table)

    from devagent.sandbox.backends import resolve_backend

    if resolve_backend() == "local":
        console.print(
            "\n[yellow]当前只有 local 可用：它防手滑，不防恶意代码。"
            "真实运行需要 DEVAGENT_ALLOW_LOCAL=1（详见 README 安全模型）。[/yellow]"
        )
    for warning in local_info.warnings:
        console.print(f"  · {warning}")


@sandbox_app.command("backends")
def sandbox_backends() -> None:
    """列出所有沙箱后端及其验证状态（verified 只能由验证脚本写入）。"""
    from devagent.sandbox.backends import (
        BACKEND_CAPABILITIES,
        BACKEND_ORDER,
        CAPABILITY_LABELS,
        LOCAL_LIMITS,
        allow_local,
        backend_status_label,
        load_records,
        resolve_backend_with_reason,
    )

    records = load_records()
    table = Table("backend", "可用", "状态", "声明能力", "验证时间", "commit", "说明")
    for name in BACKEND_ORDER:
        record = records.get(name)
        available, detail = _probe_backend(name)
        declared = BACKEND_CAPABILITIES.get(name, ())
        caps = "、".join(CAPABILITY_LABELS.get(cap, cap) for cap in declared) or "无（不提供隔离）"
        table.add_row(
            name,
            "是" if available else "否",
            backend_status_label(record),
            caps,
            (record.verified_at or "-") if record else "-",
            (record.verified_commit or "-") if record else "-",
            (record.detail if record and record.detail else detail)[:60],
        )
    console.print(table)

    chosen, reason = resolve_backend_with_reason()
    reason_text = {
        "explicit": "显式指定",
        "verified": "已验证的最强后端",
        "fallback": "兜底",
    }[reason]
    console.print(f"\n默认后端：{chosen}（{reason_text}）")
    if chosen == "local":
        state = "已设置" if allow_local() else "未设置"
        console.print(
            "[yellow]local 后端未隔离（基础检查通过），它防手滑、不防恶意代码。"
            f"真实运行需要 DEVAGENT_ALLOW_LOCAL=1（当前{state}）。[/yellow]"
        )
        for item in LOCAL_LIMITS:
            console.print(f"  · {item}")
    console.print("\n验证：`python scripts/verify_sandbox.py --backend <name>`")


def _probe_backend(name: str) -> tuple[bool, str]:
    if name == "local":
        return True, "受限子进程 + 临时 HOME（防手滑）"
    if name == "seatbelt":
        from devagent.sandbox.seatbelt import SeatbeltSandbox

        return asyncio.run(SeatbeltSandbox.probe())
    if name == "docker":
        return asyncio.run(DockerSandbox.probe())
    return False, "未知后端"


@sandbox_app.command("exec")
def sandbox_exec(
    cmd: str = typer.Argument(..., help="要执行的命令"),
    workspace: Path = typer.Option(Path("."), "--workspace"),
    timeout_s: float = typer.Option(60.0, help="超时秒数"),
) -> None:
    """在 local 沙箱里执行一条命令（用于验证超时、截断、隔离）。"""

    resolved = workspace.resolve()

    async def _run() -> ExecResult:
        sandbox = LocalSandbox(resolved, run_id="exec")
        await sandbox.start()
        try:
            return await sandbox.exec(cmd, timeout_s=timeout_s)
        finally:
            await sandbox.stop()

    result = asyncio.run(_run())
    if result.stdout:
        console.print(result.stdout)
    if result.stderr:
        console.print(f"[red]{result.stderr}[/red]")
    console.print(
        f"exit={result.exit_code} timeout={result.timed_out} "
        f"truncated={result.truncated} duration={result.duration_ms}ms"
    )
    raise typer.Exit(code=0 if result.exit_code == 0 else 3)


@app.command("tool")
def tool_command(
    name: str = typer.Argument(..., help="工具名，如 fs_edit / shell_exec / test_run"),
    args_json: str = typer.Option("{}", "--args", help="参数 JSON"),
    workspace: Path = typer.Option(Path("."), "--workspace"),
    timeout_s: float = typer.Option(120.0, help="工具超时秒数"),
) -> None:
    """直接调用一个工具（真实执行，用于手工验证）。"""
    try:
        payload = json.loads(args_json)
    except json.JSONDecodeError as exc:
        console.print(f"[red]参数不是合法 JSON: {exc}[/red]")
        raise typer.Exit(code=1) from exc

    resolved = workspace.resolve()

    async def _run() -> object:
        sandbox = LocalSandbox(resolved, run_id="adhoc")
        await sandbox.start()
        # 事件目录放系统临时区，不污染被检查的项目
        run_dir = Path(tempfile.mkdtemp(prefix="devagent-adhoc-"))
        events = EventStore(run_dir, "adhoc")
        registry = build_tools(
            dry_run=False,
            events=events,
            policy=PolicyEngine.load().as_hook(),
            sandbox=sandbox,
        )
        ctx = ToolContext(
            run_id="adhoc",
            workspace=resolved,
            sandbox=sandbox,
            language=detect_language(resolved),
        )
        try:
            return await registry.call(
                name, payload, ctx, phase=Phase.IMPLEMENT, step=1
            )
        finally:
            await sandbox.stop()

    result = asyncio.run(_run())
    console.print_json(result.model_dump_json())  # type: ignore[attr-defined]
    raise typer.Exit(code=0 if result.ok else 3)  # type: ignore[attr-defined]


@app.command("verify-dod")
def verify_dod_command(
    run_id: str = typer.Argument(..., help="要校验的 run id"),
    runs_dir: Path = typer.Option(Path("runs")),
) -> None:
    """在干净副本里重跑安装/构建/测试/启动（独立于 agent 自述）。"""
    from devagent.core.dod import summarize, verify_dod
    from devagent.lang.registry import LanguageRegistry

    store = StateStore(runs_dir, run_id)
    try:
        store.load()
    except DevAgentError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    language = LanguageRegistry.load().detect(store.workspace)
    events = EventStore(store.run_dir, run_id)
    result = asyncio.run(verify_dod(store, language=language, events=events))

    table = Table("检查项", "结果", "命令 / 说明")
    for key, value in result["checks"].items():
        detail = result["details"].get(key, {})
        note = detail.get("command") or detail.get("reason") or detail.get("path") or ""
        mark = "通过" if value is True else "未通过" if value is False else "跳过"
        table.add_row(key, mark, str(note)[:70])
    console.print(table)
    verdict = "\n[green]DoD 全绿[/green]" if result["verified"] else "\n[red]DoD 未通过[/red]"
    console.print(verdict)
    console.print(f"详情：runs/{run_id}/artifacts/dod.json  |  {summarize(result)}")
    raise typer.Exit(code=0 if result["verified"] else 3)


# --------------------------------------------------------------------------- #
# 语言配置
# --------------------------------------------------------------------------- #
languages_app = typer.Typer(help="语言配置与工具链探测")
app.add_typer(languages_app, name="languages")


@languages_app.command("list")
def languages_list(
    verify: bool = typer.Option(False, "--verify", help="探测工具链是否可用、版本是否达标"),
    lang_dir: Path = typer.Option(Path("languages"), "--dir", help="语言配置目录"),
) -> None:
    """列出支持的语言；--verify 会真的去调工具链版本命令。"""
    from devagent.lang.probe import probe_all
    from devagent.lang.registry import LanguageRegistry

    registry = LanguageRegistry.load(lang_dir if lang_dir.exists() else None)
    if not registry.ids():
        console.print(f"[red]没有找到语言配置：{lang_dir}[/red]")
        raise typer.Exit(code=1)

    if not verify:
        table = Table("id", "名称", "package manager", "实跑验证", "常见坑")
        for config in registry.all():
            table.add_row(
                config.id,
                config.display_name,
                config.package_manager or "-",
                "是" if config.verified else "否",
                str(len(config.pitfalls)),
            )
        console.print(table)
        console.print("\n加 `--verify` 探测本机工具链是否可用。")
        return

    statuses = asyncio.run(probe_all(registry.all()))
    table = Table("id", "工具链", "就绪", "缺失", "说明")
    blocked: list[str] = []
    for status in statuses:
        toolchain = ", ".join(
            f"{item.name}={item.version or '?'}" if item.found else f"{item.name}=缺"
            for item in status.toolchains
        )
        table.add_row(
            status.id,
            toolchain or "-",
            "是" if status.ready else "否",
            ", ".join(status.missing) or "-",
            status.notes[0] if status.notes else "",
        )
        if not status.ready:
            blocked.append(status.id)
    console.print(table)

    if blocked:
        console.print(f"\n[yellow]工具链不齐：{', '.join(blocked)}[/yellow]")
        for status in statuses:
            for item in status.toolchains:
                if not item.found and item.install_hint:
                    console.print(f"  · {item.name}: {item.install_hint}")
    raise typer.Exit(code=0)


@app.command("review")
def review_command(
    run_id: str = typer.Argument(..., help="要查看审查结论的 run id"),
    runs_dir: Path = typer.Option(Path("runs")),
) -> None:
    """查看某次运行的代码审查结论（读 artifacts/review.json，不重新调模型）。"""
    path = runs_dir / run_id / "artifacts" / "review.json"
    if not path.exists():
        console.print(f"[red]找不到审查报告：{path}[/red]")
        raise typer.Exit(code=1)

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        console.print(f"[red]review.json 不是合法 JSON: {exc}[/red]")
        raise typer.Exit(code=1) from exc

    verdict = data.get("verdict", "?")
    color = {"pass": "green", "pass_with_nits": "yellow", "fail": "red"}.get(verdict, "white")
    console.print(f"结论：[{color}]{verdict}[/{color}]")
    console.print(f"摘要：{data.get('summary', '')}")

    findings = data.get("findings") or []
    if not findings:
        console.print("\n无 finding。")
    else:
        table = Table("严重度", "位置", "问题", "建议")
        for item in findings:
            location = item.get("file") or "-"
            if item.get("line"):
                location = f"{location}:{item['line']}"
            table.add_row(
                item.get("severity", "?"),
                location,
                str(item.get("issue", ""))[:60],
                str(item.get("suggestion", ""))[:50],
            )
        console.print(table)

    blockers = [f for f in findings if f.get("severity") == "blocker"]
    if blockers:
        console.print(f"\n[red]{len(blockers)} 个 blocker：必须回实现阶段修掉才能交付。[/red]")
    raise typer.Exit(code=0 if verdict != "fail" else 2)


# --------------------------------------------------------------------------- #
# 评测
# --------------------------------------------------------------------------- #
evals_app = typer.Typer(help="评测集：批量跑任务并出验收报告")
app.add_typer(evals_app, name="evals")


@evals_app.command("list")
def evals_list(tasks_dir: Path = typer.Option(Path("evals/tasks"), "--dir")) -> None:
    """列出可用的评测任务。"""
    from devagent.core.tasks import load_task

    paths = sorted(tasks_dir.glob("*.yaml"))
    if not paths:
        console.print(f"[red]没有任务文件：{tasks_dir}[/red]")
        raise typer.Exit(code=1)
    table = Table("任务", "语言", "预置文件", "测试命令")
    for path in paths:
        spec = load_task(path)
        preset = len(spec.workspace)
        if spec.workspace_dir:
            preset = sum(1 for item in Path(spec.workspace_dir).rglob("*") if item.is_file())
        table.add_row(spec.id, spec.language or "-", str(preset), spec.test_command or "-")
    console.print(table)


@evals_app.command("run")
def evals_run(
    all_tasks: bool = typer.Option(False, "--all", help="跑全部任务"),
    task: list[str] = typer.Option([], "--task", help="只跑指定任务（可重复）"),
    report: Path = typer.Option(Path("reports/ACCEPTANCE.md"), "--report"),
    provider: str = typer.Option("deepseek", "--provider"),
    max_steps: int = typer.Option(60, "--max-steps"),
    budget_cost: float = typer.Option(1.5, "--budget-cost"),
    timeout_s: float = typer.Option(1500.0, "--task-timeout"),
    repeat: int = typer.Option(3, "--repeat", help="每个任务重复跑几次（≥2 可看稳定性）"),
    jobs: int = typer.Option(1, "--jobs", help="并发任务数"),
    sandbox: str | None = typer.Option(
        None, "--sandbox", help="强制指定沙箱后端（seatbelt/docker/local），默认按注册表选"
    ),
    no_experience: bool = typer.Option(
        False, "--no-experience", help="关闭经验库注入（A/B 实验用）"
    ),
    fail_on_skip: bool = typer.Option(
        False, "--fail-on-skip", help="有任务被跳过时返回非零（CI/自检脚本用）"
    ),
) -> None:
    """跑评测任务，结果写 evals/results/ 并生成验收报告。"""
    from devagent.eval.report import write_report
    from devagent.eval.runner import EvalRunner

    if no_experience:
        # 只影响本次进程：经验检索关闭，但新的经验仍会继续写入
        os.environ["DEVAGENT_NO_EXPERIENCE"] = "1"

    if not all_tasks and not task:
        console.print("[red]要么 --all，要么用 --task 指定任务[/red]")
        raise typer.Exit(code=1)

    runner = EvalRunner(
        provider=provider,
        max_steps=max_steps,
        budget_cost=budget_cost,
        task_timeout_s=timeout_s,
        sandbox_backend=sandbox,
    )
    only = list(task) if task else None
    summary = asyncio.run(runner.run_all(only=only, repeat=repeat, jobs=jobs))

    table = Table(
        "任务", "状态", "n", "单次通过率", "步数(均值±σ)", "耗时(均值±σ)", "tokens", "说明"
    )
    for item in summary.results:
        marks = {
            "pass": "[green]通过[/green]",
            "fail": "[red]失败[/red]",
            "skip": "[yellow]跳过[/yellow]",
            "unstable": "[yellow]不稳定[/yellow]",
        }
        mark = marks[item.status]
        steps_mean, steps_sd = item.step_stats
        dur_mean, dur_sd = item.duration_stats
        n_cell = f"{item.attempt_count}" + ("（样本小）" if item.sample_small else "")
        table.add_row(
            item.task_id,
            mark,
            n_cell,
            f"{item.pass_rate:.0%}",
            f"{steps_mean:.0f}±{steps_sd:.0f}",
            f"{dur_mean:.0f}s±{dur_sd:.0f}",
            f"{item.tokens:,}",
            item.reason[:40],
        )
    console.print(table)
    console.print(
        f"\n通过 {summary.pass_count} / 不稳定 {summary.unstable_count} / "
        f"失败 {summary.fail_count} / 跳过 {summary.skip_count}"
    )
    console.print(
        f"单次通过率 {summary.single_run_pass_rate:.0%}"
        f"（{summary.passed_attempts}/{summary.executed_attempts}）　"
        f"稳定任务率 {summary.stable_task_rate:.0%}"
        f"（{summary.pass_count}/{len(summary.executed_tasks)}）　"
        f"加权得分 {summary.weighted_score:.2f}"
    )
    console.print(
        f"配置：后端 {summary.backend} / --jobs {summary.jobs} / --repeat {summary.repeat}"
        f" / commit {summary.commit}"
    )

    path = write_report(summary, report)
    console.print(f"报告：{path}")
    if fail_on_skip and summary.skip_count:
        console.print(f"[red]{summary.skip_count} 个任务被跳过：skip 不是通过[/red]")
        raise typer.Exit(code=3)
    raise typer.Exit(code=0 if summary.fail_count == 0 else 2)


@evals_app.command("analyze")
def evals_analyze(
    results: Path | None = typer.Option(
        None, "--results", help="评测结果文件（默认 evals/results/latest.json）"
    ),
    write: Path | None = typer.Option(None, "--write", help="把归因报告写成 Markdown"),
    runs_dir: Path = typer.Option(Path("runs"), "--runs-dir"),
) -> None:
    """为每次失败给出终止原因、所处阶段与 A–E 归类（每条都引用留痕）。"""
    from devagent.eval.analyze import analyze_summary, render_markdown
    from devagent.eval.runner import EvalSummary, load_latest

    summary: EvalSummary | None = None
    if results is not None:
        summary = EvalSummary.model_validate_json(results.read_text(encoding="utf-8"))
    else:
        summary = load_latest()
    if summary is None:
        console.print("[red]没有可分析的评测结果[/red]")
        raise typer.Exit(code=1)

    records = analyze_summary(summary, runs_root=runs_dir)
    if not records:
        console.print("没有失败（含 unstable 中失败的尝试）。")
        return

    table = Table("任务", "run", "终止原因", "阶段", "步数", "归类", "置信度", "严重度")
    for record in records:
        table.add_row(
            record.task_id,
            record.run_id,
            record.termination,
            record.final_phase,
            str(record.steps),
            f"{record.category} {record.category_label}",
            record.confidence,
            record.severity,
        )
    console.print(table)

    counts: dict[str, int] = {}
    for record in records:
        key = record.subtype or record.category
        counts[key] = counts.get(key, 0) + 1
    console.print("归类分布：" + "，".join(f"{k}×{v}" for k, v in sorted(counts.items())))

    if write is not None:
        write.parent.mkdir(parents=True, exist_ok=True)
        write.write_text(render_markdown(records), encoding="utf-8")
        console.print(f"报告：{write}")


# --------------------------------------------------------------------------- #
# 经验库
# --------------------------------------------------------------------------- #
exp_app = typer.Typer(help="经验沉淀库")
app.add_typer(exp_app, name="experiences")


@exp_app.command("list")
def experiences_list(limit: int = typer.Option(10, "--limit")) -> None:
    """查看最近的经验。"""
    from devagent.core.experiences import ExperienceStore

    items = ExperienceStore().all()
    if not items:
        console.print("经验库为空（还没有被验证过的修复）。")
        return
    table = Table("时间", "语言", "签名", "根因", "验证依据")
    for item in items[-limit:]:
        table.add_row(
            item.ts.strftime("%m-%d %H:%M"),
            item.language or "-",
            item.signature[:40],
            item.root_cause[:50],
            item.verified_by[:30],
        )
    console.print(table)
    console.print(f"共 {len(items)} 条。")


@exp_app.command("prune")
def experiences_prune(
    max_entries: int = typer.Option(200, "--max-entries"),
    max_per_signature: int = typer.Option(2, "--per-signature"),
) -> None:
    """淘汰过期经验（同签名只留最新几条，总量封顶）。"""
    from devagent.core.experiences import ExperienceStore

    kept, dropped = ExperienceStore().prune(
        max_entries=max_entries, max_per_signature=max_per_signature
    )
    console.print(f"保留 {kept} 条，淘汰 {dropped} 条。")


@app.command("doctor")
def doctor(
    strict_permissions: bool = typer.Option(
        False, "--strict-permissions", help="配置文件权限过宽时直接失败"
    ),
) -> None:
    """体检：密钥位置与权限、沙箱后端、语言工具链。"""
    from devagent.config.secrets import DEFAULT_ENV_PATH, check_permissions
    from devagent.lang.probe import probe_all
    from devagent.lang.registry import LanguageRegistry
    from devagent.sandbox.backends import load_records

    console.print("[bold]1. 密钥[/bold]")
    target = DEFAULT_ENV_PATH.expanduser()
    if target.is_file():
        safe, detail = check_permissions(target)
        style = "green" if safe else "red"
        console.print(f"  {target}  [{style}]{detail}[/{style}]")
        if not safe and strict_permissions:
            console.print("  [red]权限过宽：请 chmod 600 后重试[/red]")
            raise typer.Exit(code=2)
    else:
        console.print(f"  {target} 不存在（可以用环境变量代替）")
    has_key = bool(os.environ.get("DEVAGENT_LLM_API_KEY"))
    console.print(f"  DEVAGENT_LLM_API_KEY：{'已设置' if has_key else '未设置'}")
    local_env = Path(".env")
    if local_env.is_file():
        suspicious = [
            line.split("=", 1)[0]
            for line in local_env.read_text(encoding="utf-8").splitlines()
            if "=" in line
            and any(
                token in line.split("=", 1)[0].upper()
                for token in ("KEY", "TOKEN", "SECRET", "PASSWORD")
            )
        ]
        if suspicious:
            console.print(
                f"  [red]项目目录的 .env 里有疑似密钥：{suspicious}。"
                "它落在 agent 的工作区内，请移到 ~/.config/devagent/env[/red]"
            )
        else:
            console.print("  项目目录的 .env 只含非密钥变量（PATH 等），可以保留")

    console.print("\n[bold]2. 沙箱后端[/bold]")
    from devagent.sandbox.backends import LOCAL_LIMITS, allow_local, resolve_backend_with_reason
    from devagent.sandbox.diagnostics import collect

    diag = asyncio.run(collect(load_records()))
    for line in diag.render():
        console.print(line)
    chosen, reason = resolve_backend_with_reason()
    console.print(f"  默认后端：{chosen}（{reason}）")
    if chosen == "local":
        state = "已设置" if allow_local() else "未设置"
        console.print(
            f"  [yellow]local 未隔离（基础检查通过）：真实运行需要 "
            f"DEVAGENT_ALLOW_LOCAL=1（当前{state}）[/yellow]"
        )
        for item in LOCAL_LIMITS:
            console.print(f"    · {item}")

    console.print("\n[bold]3. 语言工具链[/bold]")
    statuses = asyncio.run(probe_all(LanguageRegistry.load().all()))
    ready = [item.id for item in statuses if item.ready]
    missing = {item.id: item.missing for item in statuses if not item.ready}
    console.print(f"  就绪 {len(ready)}/{len(statuses)}：{', '.join(sorted(ready))}")
    if missing:
        console.print(f"  [yellow]缺失：{missing}[/yellow]")


@app.command("capabilities")
def capabilities_cmd(
    write_readme: bool = typer.Option(
        False, "--update-readme", help="把表格写回 README 的 capabilities 标记区间"
    ),
    results: Path | None = typer.Option(
        None, "--results", help="用哪份评测结果判定语言覆盖（默认 latest.json）"
    ),
) -> None:
    """能力成熟度表：已验证 / 已实现未验证 / 未实现。"""
    from devagent.eval.capabilities import all_rows, render_table, update_readme
    from devagent.eval.runner import EvalSummary, load_latest

    summary: EvalSummary | None = None
    if results is not None:
        summary = EvalSummary.model_validate_json(results.read_text(encoding="utf-8"))
    else:
        summary = load_latest()
    rows = all_rows(summary)
    console.print(render_table(rows))
    if write_readme:
        changed = update_readme(summary=summary)
        console.print("README 已更新" if changed else "README 无变化或缺少标记")


@app.command("clean")
def clean(
    runs_dir: Path = typer.Option(Path("runs"), "--runs-dir"),
    yes: bool = typer.Option(False, "--yes", help="真的删除（默认只预览）"),
    keep_last: int = typer.Option(0, "--keep-last", help="保留最近 N 个运行"),
    results: bool = typer.Option(
        False, "--results", help="同时清理 evals/results 下的历史结果（保留 latest.json）"
    ),
) -> None:
    """清理 runs/ 与临时目录。默认 dry-run，只打印将删除的路径与总大小。

    安全边界：只动 `--runs-dir` 下面的运行目录（以及可选的 evals/results 历史文件），
    不碰 ~/.config、不碰工作区之外的用户文件。路径解析后必须仍在目标目录内。
    """
    from devagent.core.clean import human_size, plan_cleanup

    plan = plan_cleanup(runs_dir, keep_last=keep_last, include_results=results)
    if not plan.entries:
        console.print("没有可清理的内容。")
        return

    table = Table("路径", "大小", "说明")
    for entry in plan.entries:
        table.add_row(str(entry.path), human_size(entry.size), entry.reason)
    console.print(table)
    console.print(
        f"共 {len(plan.entries)} 项，合计 {human_size(plan.total_size)}"
        f"（保留最近 {keep_last} 个运行）"
    )

    if not yes:
        console.print("[yellow]dry-run：没有删除任何东西。确认后加 --yes 执行。[/yellow]")
        return

    removed, freed, errors = plan.execute()
    console.print(f"已删除 {removed} 项，释放 {human_size(freed)}")
    for item in errors:
        console.print(f"[red]{item}[/red]")
    if errors:
        raise typer.Exit(code=1)


@app.command("serve")
def serve(
    host: str = typer.Option("127.0.0.1", help="监听地址（默认只允许本机）"),
    port: int = typer.Option(8000, help="端口"),
    runs_dir: Path = typer.Option(Path("runs"), "--runs-dir"),
) -> None:
    """启动对话式 Web UI。

    默认只监听 127.0.0.1：这个界面能把任意需求送进 agent，
    bind 到 0.0.0.0 等于把执行权交给网络上的任何人。
    """
    from devagent.web.app import create_app
    from devagent.web.manager import RunManager

    if host not in {"127.0.0.1", "localhost", "::1"}:
        console.print(
            f"[yellow]警告：监听 {host} 会把 agent 的执行能力暴露到本机之外。"
            "确认你清楚风险再继续。[/yellow]"
        )

    app_obj = create_app(RunManager(runs_dir=runs_dir))
    console.print(f"DevAgent UI → [bold]http://{host}:{port}[/bold]  （Ctrl+C 退出）")
    import uvicorn

    uvicorn.run(app_obj, host=host, port=port, log_level="warning")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
