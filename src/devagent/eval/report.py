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
    "tests_unchanged": "测试未改",
    "review": "审查",
}


def _fmt_cost(item) -> str:  # type: ignore[no-untyped-def]
    return f"${item.cost_usd:.4f}" if item.cost_known else "未统计"


def _status_cell(item) -> str:  # type: ignore[no-untyped-def]
    return {"pass": "通过", "fail": "失败", "skip": "跳过"}.get(item.status, item.status)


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
    add(
        f"| 通过 / 失败 / 跳过 | {summary.pass_count} / {summary.fail_count} / "
        f"{summary.skip_count} |"
    )
    add(f"| 通过率（不含跳过） | {summary.pass_rate:.0%} |")
    add(f"| 加权得分 | {summary.weighted_score:.2f} |")
    total_tokens = sum(item.tokens for item in summary.results)
    known_cost = [item.cost_usd for item in summary.results if item.cost_known]
    add(f"| 总 token | {total_tokens:,} |")
    cost_cell = (
        f"${sum(known_cost):.4f}"
        if len(known_cost) == len(summary.results)
        else "未统计（模型价目未知）"
    )
    add(f"| 总成本 | {cost_cell} |")
    add("")

    # ---------------- 明细 ----------------
    add("## 2. 逐任务结果")
    add("")
    add("| 任务 | 状态 | 步数 | 耗时 | tokens | 成本 | 关键检查 |")
    add("|---|---|---|---|---|---|---|")
    for item in summary.results:
        checks = " ".join(
            f"{_CHECK_LABELS.get(key, key)}{'✓' if value else '✗'}"
            for key, value in item.checks.items()
        )
        add(
            f"| `{item.task_id}` | {_status_cell(item)} | {item.steps} | "
            f"{item.duration_s:.0f}s | {item.tokens:,} | {_fmt_cost(item)} | {checks or '-'} |"
        )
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
    add(f"- Docker：{docker_state}（{docker.get('detail', '未探测')}）")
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
    add("")

    # ---------------- 限制 ----------------
    add("## 4. 已知限制")
    add("")
    add("这些是**当前实现做不到**的事，不要当成已完成：")
    add("")
    add("| 编号 | 限制 | 影响 |")
    add("|---|---|---|")
    add(
        "| R1 | 本机无 Docker，`local` 后端未做内核级隔离 | "
        "不能执行不可信代码；网络外连靠策略拦截，可绕过 |"
    )
    add("| R9 | 部分语言工具链缺失（见上） | 缺失语言的评测只能 `skip`，不能算通过 |")
    add("| R11 | macOS 无 cgroup，`RLIMIT_AS` 不可靠 | 内存炸弹只能事后发现，不能预防 |")
    add(
        "| R12 | 模型价目未知（`deepseek-flash` 不在价目表） | "
        "成本列显示\"未统计\"，不能用于预算决策 |"
    )
    add(
        "| R13 | 经验淘汰需手动触发（`devagent experiences prune`） | "
        "未自动执行，长期运行仍可能累积过期经验 |"
    )
    add("| R14 | 评测串行执行 | 6 个任务约 20–40 分钟，不适合频繁回归 |")
    add("")

    # ---------------- 路线图 ----------------
    add("## 5. 后续路线图")
    add("")
    add("按优先级排序，每条都写清\"为什么值得做\"：")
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
    add('cd "/Users/mingzhang.huang/developer/coding agent"')
    add("set -a; source .env; set +a")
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
    ):
        add(f"| {milestone} | `{evidence_root / folder}` | {files} |")
    add("")

    add("## 8. 一句话总结")
    add("")
    if summary.pass_rate >= 0.8:
        add(
            f"在 {len(summary.results)} 个覆盖 5 门语言的真实任务上，"
            f"通过率 {summary.pass_rate:.0%}（加权 {summary.weighted_score:.2f}），"
            "每个通过的任务都满足：干净副本可安装/可构建/测试全绿、测试未被改动、审查无 blocker。"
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
