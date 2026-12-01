# DevAgent

自主软件开发 Agent：用户用自然语言描述需求，DevAgent 在沙箱中自主完成
需求澄清 → 方案设计 → 任务拆解 → 编码 → 运行测试 → 调试修复 → 代码审查 → 交付文档，
最终产出一个**从干净环境可安装、可构建、可启动、测试全绿、带 README** 的软件项目。

> **当前状态：M2 已完成（工具层与沙箱）**
> 八阶段状态机、事件溯源、预算与防失控、LLM 抽象、14 个工具、受限子进程沙箱、策略引擎均已落地。
> **216 个测试通过**（含 35 个真实执行的集成测试）、覆盖率 78%。
> 真实模型联调与端到端交付在 M3。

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

## 现在就能跑（M2）

```bash
uv sync

# 1) 沙箱：探测后端 + 真执行
uv run devagent sandbox doctor
uv run devagent sandbox exec "python3 -c 'print(1+1)'"

# 2) 工具层：真实执行、策略拦截、超时
uv run devagent tool test_run --args '{"suite":"test","command":"python -m pytest -q"}' --workspace <项目>
uv run devagent tool shell_exec --args '{"cmd":"rm -rf /tmp/x"}'     # → POLICY_BLOCKED
uv run devagent sandbox exec --timeout-s 2 "sleep 30"               # → 2s 内被杀，无残留

# 3) 全流程（dry-run：真实文件工具 + 模拟 shell/测试/git）
uv run devagent run "做一个 Python 命令行计算器，支持加减乘除，带 pytest 测试" --dry-run
uv run devagent status <run_id>
uv run devagent replay <run_id> --tail 20
uv run devagent resume <run_id> --dry-run

# 4) 质量门
uv run ruff check src tests && uv run mypy src/devagent
uv run pytest tests -q --cov            # 全量
uv run pytest tests/integration -q -rs  # 只跑真实执行（-rs 显示 skip 原因）
```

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
