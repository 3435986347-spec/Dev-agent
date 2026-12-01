# DevAgent

自主软件开发 Agent：用户用自然语言描述需求，DevAgent 在沙箱中自主完成
需求澄清 → 方案设计 → 任务拆解 → 编码 → 运行测试 → 调试修复 → 代码审查 → 交付文档，
最终产出一个**从干净环境可安装、可构建、可启动、测试全绿、带 README** 的软件项目。

> **当前状态：M3 已完成（Python 端到端，真模型 + 真沙箱）**
> 八阶段状态机、事件溯源、预算与防失控、LLM 抽象、14 个工具、沙箱、策略引擎、干净环境 DoD 校验均已落地。
> **227 个测试通过**（含 38 个真实执行的集成测试）。
> 已用 DeepSeek 真实跑通两个任务：CLI 计算器（22 个测试、6 次 git 提交）与 FastAPI 待办 Web 应用（21 个测试、HTTP CRUD 实测可用）。

## 现在能看什么

| 文档 | 内容 |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | 技术选型与理由、分层架构、状态机、接口定义、工具层、沙箱与安全、多语言机制、防失控、可观测、评测体系、风险清单 |
| [ASSUMPTIONS.md](ASSUMPTIONS.md) | 已做假设 + 环境探测记录（含本机 Docker/密钥/工具链的真实情况） |
| [docs/MILESTONES.md](docs/MILESTONES.md) | M0–M6 每个里程碑的验收命令、实测结果与偏差记录 |
| [docs/evidence/](docs/evidence/) | 每个里程碑的原始验收输出（命令 + stdout + 退出码） |

## 设计要点（三句话）

1. **显式状态机 + 事件溯源**：八个阶段各有进入条件与可执行完成标准，状态落盘，`kill` 后可 `resume`。
2. **语言即数据**：每种语言一份 YAML 描述初始化/安装/构建/运行/测试/lint/格式化，核心代码里没有 `if language == ...`。
3. **事实来自工作区**：模型自述不算通过，只有测试退出码、HTTP 响应、DoD 干净环境校验算数。

## 现在就能跑（M3）

```bash
uv sync

# 真实跑一个项目（需要 DeepSeek 密钥，见下）
export DEVAGENT_LLM_API_KEY=sk-...
uv run devagent run "做一个待办事项 Web 应用：FastAPI /items 增删查改 + 静态页面，带 pytest 和 README" \
  --provider deepseek --no-dry-run --max-steps 60

# 独立复核（不信 agent 自述）
uv run devagent status <run_id>
uv run devagent verify-dod <run_id>     # 干净副本里重跑 install/build/test/启动
cd runs/<run_id>/workspace && uv run --no-sync pytest -q && git log --oneline

# 不烧钱的干跑（真实文件工具 + 模拟 shell/测试/git）
uv run devagent run "做一个 Python CLI 计算器" --dry-run

# 沙箱与工具手工验证
uv run devagent sandbox doctor
uv run devagent sandbox exec --timeout-s 2 "sleep 30"          # → 2s 内被杀，无残留
uv run devagent tool shell_exec --args '{"cmd":"rm -rf /tmp/x"}'  # → POLICY_BLOCKED

# 质量门
uv run ruff check src tests && uv run mypy src/devagent
uv run pytest tests -q --cov
```

密钥只经环境变量注入，**不要写进代码**。项目里已提供 `.env.example`，本地可放在 `.env`（已 gitignore）。

产物结构：`runs/<run_id>/{state.json, events.jsonl, artifacts/, workspace/}`。
dry-run 的报告会明确标注「构建与测试未真实执行」，DoD 显示"未验证"而不是"通过"。

## 安全模型（重要，请先读）

| 后端 | 能力 | 定位 |
|---|---|---|
| `local`（本机默认） | 路径收敛、env 白名单、临时 HOME、进程组超时 kill、输出上限、命令/网络策略 | **防手滑**，不防恶意代码 |
| `docker`（需安装） | 容器隔离、只读 rootfs、默认 `--network none`、内存/CPU/pids 上限 | **防恶意** |

`local` 后端**明确不承诺**以下能力，不要用它执行不可信代码：

- 无内核级网络隔离（外连靠策略拦截，可绕过）；
- 无文件系统命名空间（靠路径校验，不是 mount 隔离）；
- macOS 无 cgroup（内存上限只能事后发现）；
- 无法阻止子进程主动读取工作区外的**可读**文件（除非命中策略规则）。

默认策略见 [`policies/default.yaml`](policies/default.yaml)：递归删除、提权、强推、`curl | sh`、
读 SSH/云凭据一律拒绝；外部网络默认 `ask`，非交互模式下等同拒绝。

## 已知环境约束

- 本机**未安装 Docker** → 只能验证 `local` 后端；`docker.py` 实现完整但标记 `verified=False`。
- 本机**未设置 LLM 密钥** → 目前所有端到端验证走 Mock/Replay Provider；M3 真跑前需注入。
- 本机缺 `go` / `cargo` / `dotnet` / `shellcheck` / `ripgrep` → 相关语言配置标 `verified: false`，
  文本检索走纯 Python 兜底。

## 路线图

M1 内核 ✅ → M2 工具与沙箱 ✅ → M3 Python 端到端 → M4 多语言 → M5 修复与审查闭环 → M6 评测与验收报告。
