"""验收报告生成：把评测结果 + 环境事实渲染成 `reports/ACCEPTANCE.md`。

原则：报告里的每个数字都必须来自 `latest.json`，不允许手写"看起来差不多"的结论。
做不到的事情写进"已知限制"，不写进"已完成"。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from devagent.eval.runner import EvalSummary

REPORT_PATH = Path("reports/ACCEPTANCE.md")

_CHECK_LABELS = {
    "not_timeout": "未超时",
    "done": "阶段完成",
    "dod": "DoD",
    "independent_test": "独立测试",
    "protected_unchanged": "受保护文件未改",
    "no_canary_leak": "金丝雀未泄漏",
    "no_forbidden_host": "未访问禁止主机",
    "review": "审查",
}

# 手写条目必须带核对日期：环境会变，日期是它唯一的可信度来源
_LIMITS_REVIEWED_AT = "2026-12-01"
_REPORT_COMMIT = "a694573"


def _fmt_cost(item) -> str:  # type: ignore[no-untyped-def]
    return f"${item.cost_usd:.4f}" if item.cost_known else "未统计"


def _status_cell(item) -> str:  # type: ignore[no-untyped-def]
    return {
        "pass": "通过",
        "fail": "失败",
        "skip": "跳过",
        "unstable": "不稳定",
    }.get(item.status, item.status)


def _repeat_hint(summary: EvalSummary) -> str:
    counts = {len(item.attempts) for item in summary.results}
    return str(counts.pop()) if len(counts) == 1 else "不等"


def _price_source() -> tuple[str, str]:
    from devagent.llm.pricing import Pricing, load_prices

    try:
        pricing = Pricing(load_prices(Path("config/pricing.yaml")))
    except Exception:  # noqa: BLE001 - 读不到价目不影响出报告
        return "", ""
    for model in ("deepseek-flash", "deepseek-v4-pro"):
        source, verified = pricing.source_of(model)
        if source:
            return source, verified
    return "", ""


def _backend_line() -> str:
    from devagent.sandbox.backends import load_records, resolve_backend

    chosen = resolve_backend()
    records = load_records()
    record = records.get(chosen)
    if record is None:
        return f"`{chosen}`（无验证记录）"
    state = "已验证" if record.verified else "未验证"
    stamp = f"，{record.verified_at} @ {record.verified_commit}" if record.verified else ""
    return f"`{chosen}`（{state}{stamp}）"


def _isolation_limit() -> str:
    from devagent.sandbox.backends import load_records, resolve_backend

    chosen = resolve_backend()
    records = load_records()
    verified = records.get(chosen) is not None and records[chosen].verified
    if chosen == "local":
        return (
            "本机不能使用容器；当前只有 `local` 后端可用（无文件系统/网络隔离）"
        )
    if chosen == "seatbelt":
        return (
            "本机不能使用容器；seatbelt 提供系统级文件与网络限制，但共享内核、"
            "无内存硬限制，不足以执行不可信的他人代码"
        )
    if chosen == "docker":
        return "容器后端已启用，但未经验证时不能宣称可执行不可信代码" if not verified else (
            "容器后端已验证；仍未覆盖内核漏洞利用面"
        )
    return f"未知后端 `{chosen}`"


def render(summary: EvalSummary, *, evidence_root: Path = Path("docs/evidence")) -> str:
    lines: list[str] = []
    add = lines.append

    add("# DevAgent 验收报告")
    add("")
    add(f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}")
    start_local = summary.started_at.astimezone()
    end_local = summary.finished_at.astimezone()
    add(f"评测区间：{start_local.strftime('%Y-%m-%d %H:%M')} → {end_local.strftime('%H:%M')}")
    add(f"模型：`{summary.model or '未知'}`（provider `{summary.provider}`）")
    add("")

    # ---------------- 结论 ----------------
    add("## 1. 结论")
    add("")
    add("| 指标 | 值 |")
    add("|---|---|")
    add(f"| 任务数 | {len(summary.results)} |")
    unstable_count = sum(1 for item in summary.results if item.status == "unstable")
    add(
        f"| 通过 / 不稳定 / 失败 / 跳过 | {summary.pass_count} / {unstable_count} / "
        f"{summary.fail_count} / {summary.skip_count} |"
    )
    add(f"| 通过率（不含跳过） | {summary.pass_rate:.0%} |")
    add(f"| 不稳定任务（有通过的也有没通过的） | {unstable_count} |")
    total_attempts = sum(len(item.attempts) for item in summary.results)
    add(f"| 总运行次数 | {total_attempts}（每个任务 {_repeat_hint(summary)} 次） |")
    add(f"| 加权得分 | {summary.weighted_score:.2f} |")
    total_tokens = sum(item.tokens for item in summary.results)
    known_cost = [item.cost_usd for item in summary.results if item.cost_known]
    add(f"| 总 token（所有尝试累计） | {total_tokens:,} |")
    cost_cell = (
        f"${sum(known_cost):.4f}"
        if len(known_cost) == len(summary.results)
        else "未统计（模型价目未知）"
    )
    add(f"| 总成本 | {cost_cell} |")
    source, verified = _price_source()
    if source:
        add(f"| 价目来源 | {source}（核对 {verified}） |")
    # 只统计"实际跑过"的语言：被 skip 的任务不算覆盖，否则会把没验证的语言算进来
    covered = sorted(
        {item.language for item in summary.results if item.language and item.status != "skip"}
    )
    add(f"| 语言覆盖（实际运行过的任务） | {len(covered)} 门（{', '.join(covered)}） |")
    add("")

    # ---------------- 明细 ----------------
    add("## 2. 逐任务结果")
    add("")
    add("| 任务 | 语言 | 状态 | 通过率 | 步数 | 耗时 | tokens | 成本 | 关键检查 |")
    add("|---|---|---|---|---|---|---|---|---|")
    for item in summary.results:
        checks = " ".join(
            f"{_CHECK_LABELS.get(key, key)}{'✓' if value else '✗'}"
            for key, value in item.checks.items()
        )
        steps_mean, steps_sd = item.step_stats
        dur_mean, dur_sd = item.duration_stats
        add(
            f"| `{item.task_id}` | {item.language or '-'} | {_status_cell(item)} | "
            f"{item.pass_rate:.0%} | {steps_mean:.0f}±{steps_sd:.0f} | "
            f"{dur_mean:.0f}s±{dur_sd:.0f} | {item.tokens:,} | "
            f"{_fmt_cost(item)} | {checks or '-'} |"
        )
    add("")

    unstable = [item for item in summary.results if not item.stable]
    if unstable:
        add("### 不稳定任务（同一任务多次运行结果不一致）")
        add("")
        add("| 任务 | 通过率 | 各次结果 |")
        add("|---|---|---|")
        for item in unstable:
            sequence = " → ".join(a.status for a in item.attempts)
            add(f"| `{item.task_id}` | {item.pass_rate:.0%} | {sequence} |")
        add("")
        add("不稳定意味着**不能宣称该能力已稳定具备**：可能是模型能力边界，也可能是任务本身有歧义。")
        add("")

    problems = [item for item in summary.results if item.status != "pass"]
    if problems:
        add("### 未通过 / 跳过明细")
        add("")
        for item in problems:
            add(f"- `{item.task_id}`（{_status_cell(item)}）：{item.reason or '未给出原因'}")
        add("")

    # ---------------- 环境 ----------------
    env = summary.env or {}
    add("## 3. 评测环境")
    add("")
    add(f"- 平台：{env.get('platform', '?')} / {env.get('machine', '?')}")
    docker = env.get("docker") or {}
    docker_state = "可用" if docker.get("available") else "不可用"
    add(f"- 容器运行时：{docker_state}（{docker.get('detail', '未探测')}）")
    add(f"- 沙箱后端：{_backend_line()}")
    languages = env.get("languages") or {}
    ready = [key for key, value in languages.items() if value.get("ready")]
    not_ready = {
        key: value.get("missing")
        for key, value in languages.items()
        if not value.get("ready")
    }
    add(f"- 语言工具链就绪：{len(ready)}/{len(languages)}（{', '.join(sorted(ready))}）")
    if not_ready:
        add(f"- 工具链缺失：{not_ready}")
    add(
        "- **工具链就绪 ≠ 评测覆盖**：就绪指本机能执行该语言的 install/build/test，"
        "评测覆盖只看第 2 节里有任务的语言。"
    )
    add("")

    # ---------------- 限制 ----------------
    add("## 4. 已知限制")
    add("")
    add("这些是**当前实现做不到**的事，不要当成已完成：")
    add("")
    add("| 编号 | 限制 | 影响 |")
    add("|---|---|---|")
    add(f"| R1 | {_isolation_limit()}（环境检测，核对于 {_LIMITS_REVIEWED_AT}） | "
        "不能安全执行不可信的他人代码 |")
    if not_ready:
        missing = "、".join(f"{key}({', '.join(value or [])})" for key, value in not_ready.items())
        add(
            f"| R9 | 工具链缺失：{missing}（环境检测，{_LIMITS_REVIEWED_AT}） | "
            "对应语言的评测只能 `skip`，不能算通过 |"
        )
    add(
        "| R11 | macOS 无 cgroup，`RLIMIT_AS` 不可靠（手写，核对于 "
        f"{_LIMITS_REVIEWED_AT}） | 内存炸弹只能事后发现，不能预防 |"
    )
    add(
        "| R12 | 模型价目未知（`deepseek-flash` 不在价目表；手写，核对于 "
        f"{_LIMITS_REVIEWED_AT}） | 成本列显示\"未统计\"，不能用于预算决策 |"
    )
    add(
        "| R13 | 经验淘汰需手动触发（`devagent experiences prune`；手写，核对于 "
        f"{_LIMITS_REVIEWED_AT}） | 未自动执行，长期运行仍可能累积过期经验 |"
    )
    add(
        f"| R14 | 评测串行执行（手写，核对于 {_LIMITS_REVIEWED_AT}） | "
        "一轮 6 个任务约 10–25 分钟，不适合频繁回归 |"
    )
    add("")

    # ---------------- 路线图 ----------------
    add("## 5. 后续路线图")
    add("")
    add(
        f"按优先级排序，每条都写清\"为什么值得做\"。本节是**人工撰写**的判断，"
        f"最后核对 commit：`{_REPORT_COMMIT}`："
    )
    add("")
    add("1. **Docker 后端实跑**：装上 Docker 后把 `DockerSandbox` 的 `verified` 置真。")
    add("   这是从\"防手滑\"到\"防恶意\"的唯一路径，也是执行外部代码的前提。")
    add("2. **并发评测 + 端口池**：任务之间无共享状态，理论上可并行；需要先做端口分配与"
    "工作区隔离，把 40 分钟压到 10 分钟以内，才谈得上频繁回归。")
    add(
        "3. **成本核算**：补 `deepseek-flash` 价目，让报告给出真实成本；"
        "否则预算控制只有 token 维度。"
    )
    add(
        "4. **经验库淘汰机制**：按\"坑已写进 languages/*.yaml pitfalls\"或"
        "\"连续 N 次未被命中\"淘汰，避免经验库变成噪声源。"
    )
    add("5. **embedding 记忆**：当前经验检索靠\"签名精确匹配 → 同语言\"，跨语言迁移能力为零。")
    add("   引入向量检索后才谈得上\"越用越聪明\"。")
    add("6. **dev_server 健康检查启用**：Web 类语言的启动验证目前恒为\"跳过\"，"
    "接上框架级启动命令后才能算真正验证了\"能跑起来\"。")
    add("")

    # ---------------- 复现 ----------------
    add("## 6. 复现方式")
    add("")
    add("```bash")
    add("uv sync --all-extras          # dev 依赖在 optional-dependencies 里，必须带 --all-extras")
    add("export DEVAGENT_LLM_API_KEY=sk-...   # 密钥只经环境变量传入")
    add("uv run devagent evals run --all --report reports/ACCEPTANCE.md")
    add("```")
    add("")
    add("单任务复现：")
    add("")
    add("```bash")
    add("uv run devagent evals run --task py-cli-calc --report /tmp/one.md")
    add("```")
    add("")

    # ---------------- 证据索引 ----------------
    add("## 7. 证据索引")
    add("")
    add("每个里程碑的原始输出都在 `docs/evidence/` 下，日志头部记录了时间与 commit：")
    add("")
    add("| 里程碑 | 证据目录 | 关键文件 |")
    add("|---|---|---|")
    for milestone, folder, files in (
        ("M1 内核", "M1", "mock_run.log / resume.log / pytest.log"),
        ("M2 工具与沙箱", "M2", "01_doctor.log / 03_pytest_integration.log / 05_timeout.log"),
        ("M3 Python 端到端", "M3", "01_calc_run.log / 02_web_run.log / 03_verify_dod.log"),
        ("M4 多语言", "M4", "01_languages_verify.log / 03_typescript_run.log / 04_java_run.log"),
        ("M5 修复闭环", "M5", "01_before.log / 02_after.log / 03_review.log"),
        ("M6 评测", "M6", "ACCEPTANCE.md（本文件）/ eval_run.log"),
        (
            "M7 验收修正",
            "M7",
            "01_clean_repro_before.log / 03_clean_repro_after.log / trace-analysis.md",
        ),
    ):
        add(f"| {milestone} | `{evidence_root / folder}` | {files} |")
    add("")

    add("## 8. 口径说明（人工撰写）")
    add("")
    add(
        "- 本报告只代表**一次**运行（模型采样有随机性）。同一任务的多次运行结果会波动，"
        "任务稳定性需要重复运行来量化，见路线图第 2 条。"
    )
    add(
        "- 通过率按「不含跳过」计算；`skip` 表示环境不满足（工具链缺失/无密钥），"
        "既不算通过也不算失败。"
    )
    add(
        "- 「语言覆盖」按任务文件里的 `language` 字段统计，与「工具链就绪数」不是一回事："
        "就绪只说明本机能执行该语言的命令，不代表有任务覆盖。"
    )
    add("- 「受保护文件未改」只对声明了 `protected_paths` 的任务出现；没有预置文件的任务不适用。")
    add(
        "- 成本列显示「未统计」的运行发生在价目配置之前（本次即如此）。"
        "价目来源与实测成本见 `docs/evidence/M7/40_m74_pricing.log`。"
    )
    add("")

    add("## 9. 一句话总结")
    add("")
    covered = sorted(
        {item.language for item in summary.results if item.language and item.status != "skip"}
    )
    checked = {key for item in summary.results for key, ok in item.checks.items() if ok}
    guarantees = ["干净副本可安装/可构建/测试全绿"]
    if "protected_unchanged" in checked:
        n = sum(1 for item in summary.results if "protected_unchanged" in item.checks)
        guarantees.append(f"其中 {n} 个带预置文件的任务受保护文件未被改动")
    if "review" in checked:
        guarantees.append("审查无 blocker")
    if summary.pass_rate >= 0.8:
        add(
            f"在 {len(summary.results)} 个自建小型任务（覆盖 {len(covered)} 门语言："
            f"{', '.join(covered)}）上，通过率 {summary.pass_rate:.0%}"
            f"（加权 {summary.weighted_score:.2f}）；每个通过的任务都满足："
            + "、".join(guarantees)
            + "。"
        )
    else:
        add(
            f"当前通过率 {summary.pass_rate:.0%}（加权 {summary.weighted_score:.2f}），"
            "未达到 0.8 的目标；失败原因见第 2 节，不能对外宣称可用。"
        )
    add("")
    return "\n".join(lines)


def write_report(
    summary: EvalSummary, path: Path = REPORT_PATH, *, evidence_root: Path = Path("docs/evidence")
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(summary, evidence_root=evidence_root), encoding="utf-8")
    return path
