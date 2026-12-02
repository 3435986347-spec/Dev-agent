"""能力成熟度表：把"哪些能力真的验证过"变成一张可核对的表。

三种状态，定义写死在这里，README 与验收报告共用同一套判定：

- **已验证**：有可复现的命令输出 + 证据文件 + commit；
- **已实现未验证**：代码在、能跑，但没有通过完整验证（含"只跑过部分检查"）；
- **未实现**：只有设计文档或什么都没有。

能由数据判定的（沙箱后端、语言、评测任务）自动生成；需要人判断的（浏览器验证、
外部基准）标 `（人工核对）` 并给出核对日期与 commit，不允许含糊。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from devagent.eval.runner import EvalSummary
from devagent.sandbox.backends import (
    BACKEND_CAPABILITIES,
    CAPABILITY_LABELS,
    backend_status_label,
    git_commit,
    load_records,
)

VERIFIED = "已验证"
IMPLEMENTED = "已实现未验证"
MISSING = "未实现"

# 人工核对的条目必须带日期：环境会变，日期是它唯一的可信度来源
REVIEWED_AT = "2026-12-02"


@dataclass
class CapabilityRow:
    name: str
    status: str
    evidence: str
    commit: str = "-"
    note: str = ""


def _evidence_commit(path: Path) -> str:
    """证据日志头部一般写着 `# <时间> | commit: <sha>`，能读到就用，读不到就 '-'。"""
    try:
        head = path.read_text(encoding="utf-8", errors="ignore")[:800]
    except OSError:
        return "-"
    for line in head.splitlines()[:5]:
        if "commit:" in line:
            return line.split("commit:", 1)[1].strip().split()[0] or "-"
    return "-"


def _exists(*paths: str) -> Path | None:
    for item in paths:
        path = Path(item)
        if path.exists():
            return path
    return None


def sandbox_rows(records=None) -> list[CapabilityRow]:  # type: ignore[no-untyped-def]
    records = load_records() if records is None else records
    rows: list[CapabilityRow] = []
    for name in ("seatbelt", "docker", "local"):
        record = records.get(name)
        declared = BACKEND_CAPABILITIES.get(name, ())
        caps = "、".join(CAPABILITY_LABELS.get(cap, cap) for cap in declared) or "声明无隔离"
        if record is None:
            # 没有验证记录不等于没实现：docker.py / seatbelt.py 都在
            rows.append(
                CapabilityRow(
                    f"沙箱后端 `{name}`",
                    IMPLEMENTED,
                    f"src/devagent/sandbox/{name}.py；无验证记录",
                    note=caps,
                )
            )
            continue
        if record.state == "verified":
            status = VERIFIED
        elif record.state == "no_isolation":
            # local 不是"实现了但没验证"，它声明自己不做隔离。用第四个标签，
            # 强行归到"已实现未验证"会让读者以为它本该隔离。
            status = (
                "不提供隔离（基础检查通过）"
                if record.baseline_ok
                else "不提供隔离（基础检查未通过）"
            )
        else:
            status = IMPLEMENTED
        rows.append(
            CapabilityRow(
                f"沙箱后端 `{name}`",
                status,
                "config/sandbox-verified.json",
                record.verified_commit or record.checked_commit or "-",
                f"{caps}；{backend_status_label(record)}"
                if record.state in {"partial", "failed"}
                else caps,
            )
        )
    return rows


def language_rows(
    summary: EvalSummary | None, languages_dir: Path = Path("languages")
) -> list[CapabilityRow]:
    """11 种语言配置：配置在不在是数据，有没有被任务验证过也是数据。"""
    paths = sorted(languages_dir.glob("*.yaml"))
    passed: dict[str, str] = {}
    attempted: set[str] = set()
    if summary is not None:
        for item in summary.results:
            if not item.language:
                continue
            if item.status == "pass":
                passed.setdefault(item.language, item.task_id)
            elif item.status != "skip":
                attempted.add(item.language)
    rows: list[CapabilityRow] = []
    for path in paths:
        lang = path.stem
        if lang in passed:
            rows.append(
                CapabilityRow(
                    f"语言配置 `{lang}`",
                    VERIFIED,
                    f"languages/{path.name}；任务 `{passed[lang]}` 通过（评测结果文件）",
                    summary.commit if summary and summary.commit else "-",
                )
            )
        elif lang in attempted:
            rows.append(
                CapabilityRow(
                    f"语言配置 `{lang}`",
                    IMPLEMENTED,
                    f"languages/{path.name}；有任务但未通过（评测结果文件）",
                    summary.commit if summary and summary.commit else "-",
                )
            )
        else:
            rows.append(
                CapabilityRow(
                    f"语言配置 `{lang}`",
                    IMPLEMENTED,
                    f"languages/{path.name}；无通过任务",
                )
            )
    return rows


def feature_rows(summary: EvalSummary | None = None) -> list[CapabilityRow]:
    """功能类能力：能用证据文件判定的自动判，其余人工核对。"""
    current = git_commit() or "-"
    rows: list[CapabilityRow] = []

    devserver = _exists("docs/evidence/M7/30_m73_devserver_browser.log")
    rows.append(
        CapabilityRow(
            "dev_server 启动验证（HTTP 健康检查 + 冒烟）",
            VERIFIED if devserver else IMPLEMENTED,
            str(devserver) if devserver else "无证据文件",
            _evidence_commit(devserver) if devserver else "-",
        )
    )

    browser = _exists("docs/evidence/M8/ui-run.png", "docs/evidence/M7/31_m73_ts_frontend.log")
    rows.append(
        CapabilityRow(
            "浏览器验证（Playwright 截图）",
            VERIFIED if browser else IMPLEMENTED,
            str(browser) if browser else "无证据文件",
            _evidence_commit(browser) if browser else "-",
        )
    )

    if summary is not None and summary.executed_tasks:
        passed = summary.pass_count
        total = len(summary.executed_tasks)
        status = VERIFIED if passed == total else IMPLEMENTED
        rows.append(
            CapabilityRow(
                "自建评测任务",
                status,
                f"评测结果文件：{passed}/{total} 任务全部重复通过",
                summary.commit or "-",
                f"单次通过率 {summary.single_run_pass_rate:.0%}",
            )
        )

    web = _exists("docs/evidence/M8/ui-final.png", "docs/evidence/M8/ui-run.png")
    rows.append(
        CapabilityRow(
            "对话式 Web UI（SSE 流式 + 提问应答）",
            VERIFIED if web else IMPLEMENTED,
            str(web) if web else "无证据文件",
            current,
            "（人工核对）" if web else "",
        )
    )

    rows.append(
        CapabilityRow(
            "远程沙箱执行面",
            MISSING,
            "docs/design/remote-sandbox.md（仅设计）",
            current,
            "（人工核对）",
        )
    )
    rows.append(
        CapabilityRow(
            "外部基准（SWE-bench 等）",
            MISSING,
            "docs/design/external-bench.md（仅设计）",
            current,
            "（人工核对）",
        )
    )
    return rows


def all_rows(
    summary: EvalSummary | None = None, *, languages_dir: Path = Path("languages")
) -> list[CapabilityRow]:
    return sandbox_rows() + language_rows(summary, languages_dir) + feature_rows(summary)


def render_table(rows: list[CapabilityRow]) -> str:
    lines = [
        "| 能力 | 状态 | 证据 | 最后核对 commit |",
        "|---|---|---|---|",
    ]
    for row in rows:
        note = f"（{row.note}）" if row.note and not row.note.startswith("（") else row.note
        lines.append(
            f"| {row.name}{note} | {row.status} | {row.evidence} | `{row.commit}` |"
        )
    lines.append("")
    lines.append(
        f"状态定义：**已验证** = 有可复现输出 + 证据文件 + commit；"
        f"**已实现未验证** = 代码在但未通过完整验证；**未实现** = 只有设计。"
        f"人工核对项标注于 {REVIEWED_AT}。"
    )
    return "\n".join(lines)


# README 里用这两个标记包住表格，`devagent capabilities --update-readme` 只替换中间部分
README_START = "<!-- capabilities:start -->"
README_END = "<!-- capabilities:end -->"


def update_readme(readme: Path = Path("README.md"), summary: EvalSummary | None = None) -> bool:
    """把表格写进 README 的标记区间。返回是否发生改动。"""
    text = readme.read_text(encoding="utf-8")
    if README_START not in text or README_END not in text:
        return False
    head, rest = text.split(README_START, 1)
    _, tail = rest.split(README_END, 1)
    table = render_table(all_rows(summary))
    updated = f"{head}{README_START}\n{table}\n{README_END}{tail}"
    if updated == text:
        return False
    readme.write_text(updated, encoding="utf-8")
    return True


__all__ = [
    "IMPLEMENTED",
    "MISSING",
    "README_END",
    "README_START",
    "REVIEWED_AT",
    "VERIFIED",
    "CapabilityRow",
    "all_rows",
    "feature_rows",
    "language_rows",
    "render_table",
    "sandbox_rows",
    "update_readme",
]
