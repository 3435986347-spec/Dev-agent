# DevAgent

自主软件开发 Agent：用户用自然语言描述需求，DevAgent 在沙箱中自主完成
需求澄清 → 方案设计 → 任务拆解 → 编码 → 运行测试 → 调试修复 → 代码审查 → 交付文档，
最终产出一个**从干净环境可安装、可构建、可启动、测试全绿、带 README** 的软件项目。

> **当前状态：M1 已完成（内核）**
> 八阶段状态机、事件溯源、预算与防失控、LLM 抽象、文件工具、角色提示词均已落地，
> 147 个单元测试通过、覆盖率 83%。真实沙箱与真实模型在 M2 / M3 接入。

## 现在能看什么

| 文档 | 内容 |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | 技术选型与理由、分层架构、状态机、接口定义、工具层、沙箱与安全、多语言机制、防失控、可观测、评测体系、风险清单 |
| [ASSUMPTIONS.md](ASSUMPTIONS.md) | 16 条已做假设 + 环境探测记录（含本机 Docker/密钥/工具链的真实情况） |
| [docs/MILESTONES.md](docs/MILESTONES.md) | M0–M6 每个里程碑的验收命令与通过标准 |

## 设计要点（三句话）

1. **显式状态机 + 事件溯源**：八个阶段各有进入条件与可执行完成标准，状态落盘，`kill` 后可 `resume`。
2. **语言即数据**：11 门语言各一份 YAML 描述初始化/安装/构建/运行/测试/lint/格式化，核心代码里没有 `if language == ...`。
3. **事实来自工作区**：模型自述不算通过，只有测试退出码、HTTP 响应、`verify-dod` 干净环境校验算数。

## 现在就能跑（M1）

```bash
uv sync

# 全流程：真实文件工具 + 模拟 shell/测试/git
uv run devagent run "做一个 Python 命令行计算器，支持加减乘除，带 pytest 测试" --dry-run

uv run devagent status <run_id>        # 状态、用量、DoD
uv run devagent replay <run_id> --tail 20   # 按事件序号回放
uv run devagent resume <run_id> --dry-run   # 中断后恢复
uv run devagent list

# 质量门
uv run ruff check src tests && uv run mypy src/devagent/core src/devagent/llm
uv run pytest tests/unit -q --cov
```

产物结构：`runs/<run_id>/{state.json, events.jsonl, artifacts/, workspace/}`。
dry-run 的报告会明确标注「构建与测试未真实执行」，DoD 显示"未验证"而不是"通过"。

## 已知环境约束（来自 M0 探测）

- 本机**未安装 Docker** → 沙箱默认走受限子进程后端；隔离定位是"防手滑"，不承诺防恶意代码。装 Docker 后零改动切换。
- 本机**未设置任何 LLM 密钥** → M1–M2 用 Mock/Replay Provider 完成验证；M3 真跑前需注入。
- 本机缺 `go` / `cargo` / `dotnet` / `shellcheck` / `ripgrep` → 相关语言配置标记 `verified: false`，检索有纯 Python 兜底。

## 路线图

M1 内核 → M2 工具与沙箱 → M3 Python 端到端 → M4 多语言 → M5 修复与审查闭环 → M6 评测与验收报告。
