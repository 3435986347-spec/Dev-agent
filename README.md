# DevAgent

自主软件开发 Agent：用户用自然语言描述需求，DevAgent 在沙箱中自主完成
需求澄清 → 方案设计 → 任务拆解 → 编码 → 运行测试 → 调试修复 → 代码审查 → 交付文档，
最终产出一个**从干净环境可安装、可构建、可启动、测试全绿、带 README** 的软件项目。

> **当前状态：M7.0 已完成（验收与修正）**
> 八阶段状态机、事件溯源、预算与防失控、LLM 抽象、14 个工具、沙箱、策略引擎、干净环境 DoD 校验、
> 11 份语言配置、任务文件、经验沉淀与淘汰、绿点回滚、评测集均已落地。
> **330 个测试通过**（共 331 个，其中 61 个是真实执行的集成测试），覆盖率 76%。
>
> **评测结果（最近一次全量）：6 个自建小型任务，覆盖 4 门语言（python/go/java/typescript），
> 5 通过 / 1 失败，加权 0.83。** 失败的是 `py-cli-calc`：模型自设"负数操作数"用例后 3 轮未修好。
> 同一任务在另外三次运行里都是通过的——**单次结果波动大，稳定性要等重复运行来量化**。
> 详见 [reports/ACCEPTANCE.md](reports/ACCEPTANCE.md) 与
> [docs/evidence/M7/trace-analysis.md](docs/evidence/M7/trace-analysis.md)。

## 现在能看什么

| 文档 | 内容 |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | 技术选型与理由、分层架构、状态机、接口定义、工具层、沙箱与安全、多语言机制、防失控、可观测、评测体系、风险清单 |
| [ASSUMPTIONS.md](ASSUMPTIONS.md) | 已做假设 + 环境探测记录（含本机 Docker/密钥/工具链的真实情况） |
| [docs/MILESTONES.md](docs/MILESTONES.md) | M0–M6 每个里程碑的验收命令、实测结果与偏差记录 |
| [docs/evidence/](docs/evidence/) | 每个里程碑的原始验收输出（命令 + stdout + 退出码） |
| [reports/ACCEPTANCE.md](reports/ACCEPTANCE.md) | 评测结果、已知限制、后续路线图 |
| [evals/README.md](evals/README.md) | 评测集的字段说明与判定规则 |
| [docs/evals-gap.md](docs/evals-gap.md) | 评测任务 vs M0 要求的逐条对照（哪些能力其实没被验证） |
| [docs/language-verification.md](docs/language-verification.md) | 11 门语言各自实际执行到哪一级 |

## 设计要点（三句话）

1. **显式状态机 + 事件溯源**：八个阶段各有进入条件与可执行完成标准，状态落盘，`kill` 后可 `resume`。
2. **语言即数据**：11 门语言各一份 YAML 描述初始化/安装/构建/运行/测试/lint/格式化 + 常见坑，
   核心代码里没有按语言名分支的判断（有单元测试守着）。加一门语言只该新增 YAML。
3. **事实来自工作区**：模型自述不算通过，只有测试退出码、HTTP 响应、DoD 干净环境校验算数。

## 现在就能跑

```bash
# --all-extras 是必须的：pytest/ruff/mypy 都在 [project.optional-dependencies].dev 里，
# 只跑 `uv sync` 会装不上 pytest，测试根本起不来。
uv sync --all-extras

# 真实跑一个项目（需要 DeepSeek 密钥，见下）
export DEVAGENT_LLM_API_KEY=sk-...
# --provider deepseek 自带端点与模型默认值（api.deepseek.com/v1 + deepseek-flash），
# 想换模型再显式设置 DEVAGENT_LLM_MODEL / DEVAGENT_LLM_BASE_URL
uv run devagent run "做一个待办事项 Web 应用：FastAPI /items 增删查改 + 静态页面，带 pytest 和 README" \
  --provider deepseek --no-dry-run --max-steps 60

# 独立复核（不信 agent 自述）
uv run devagent status <run_id>
uv run devagent verify-dod <run_id>     # 干净副本里重跑 install/build/test/启动
cd runs/<run_id>/workspace && uv run --no-sync pytest -q && git log --oneline

# 不烧钱的干跑（真实文件工具 + 模拟 shell/测试/git）
uv run devagent run "做一个 Python CLI 计算器" --dry-run

# 修复类任务：预置失败测试的仓库，让 agent 修到全绿
uv run devagent run --task evals/tasks/bugfix-py-broken.yaml \
  --provider deepseek --no-dry-run --max-steps 50
uv run devagent review <run_id>        # 查看审查结论（读 review.json）
tail -2 memory/experiences.jsonl       # 经验沉淀

# 评测集：6 个任务，串行跑完出验收报告
uv run devagent evals list
uv run devagent evals run --all --report reports/ACCEPTANCE.md

# 语言配置：列出 11 门语言并探测本机工具链
uv run devagent languages list
uv run devagent languages list --verify

# 沙箱与工具手工验证
uv run devagent sandbox doctor
uv run devagent sandbox exec --timeout-s 2 "sleep 30"          # → 2s 内被杀，无残留
uv run devagent tool shell_exec --args '{"cmd":"rm -rf /tmp/x"}'  # → POLICY_BLOCKED

# 质量门
uv run ruff check src tests && uv run mypy src/devagent
uv run pytest tests -q --cov
```

密钥只经环境变量注入，**不要写进代码**。变量清单见 `.env.example`。

> 安全提示：`.env` 放在项目目录里意味着 agent 的工作区里有一份明文密钥。
> M7.1 起支持从 `~/.config/devagent/env`（工作区之外、权限 0600）加载，推荐改用那个位置。

### 环境变量

| 变量 | 必填 | 说明 |
|---|---|---|
| `DEVAGENT_LLM_API_KEY` | 真实运行必填 | 模型密钥；建议用额度受限的专用 key |
| `DEVAGENT_LLM_BASE_URL` | 否 | 默认随 provider 走（deepseek → `https://api.deepseek.com/v1`） |
| `DEVAGENT_LLM_MODEL` | 否 | 默认 `deepseek-flash` |
| `DEVAGENT_ALLOW_LOCAL` | 见安全模型 | 允许使用 `local` 后端（M7.1 起非测试场景需显式开启） |

产物结构：`runs/<run_id>/{state.json, events.jsonl, artifacts/, workspace/}`。
dry-run 的报告会明确标注「构建与测试未真实执行」，DoD 显示"未验证"而不是"通过"。

## 安全模型（重要，请先读）

| 后端 | 能力 | 定位 |
|---|---|---|
| `local`（本机默认） | 路径收敛、env 白名单、临时 HOME、进程组超时 kill、输出上限、命令/网络策略 | **防手滑**，不防恶意代码 |
| `docker`（需安装） | 容器隔离、只读 rootfs、默认 `--network none`、内存/CPU/pids 上限 | **防恶意** |

交付前有两道机器可执行的硬闸门（不依赖人工看 diff）：

1. **测试完整性**：预置测试文件的 sha256 在任务开始时记录，交付前比对；被改动即禁止交付；
2. **审查结论**：`review.json` 的 `verdict=fail` 时禁止进入交付阶段。

`local` 后端**明确不承诺**以下能力，不要用它执行不可信代码：

- 无内核级网络隔离（外连靠策略拦截，可绕过）；
- 无文件系统命名空间（靠路径校验，不是 mount 隔离）；
- macOS 无 cgroup（内存上限只能事后发现）；
- 无法阻止子进程主动读取工作区外的**可读**文件（除非命中策略规则）。

默认策略见 [`policies/default.yaml`](policies/default.yaml)：递归删除、提权、强推、`curl | sh`、
读 SSH/云凭据一律拒绝；外部网络默认 `ask`，非交互模式下等同拒绝。

## 已知环境约束

- 本机**未安装 Docker** → 只能验证 `local` 后端；`docker.py` 实现完整但标记 `verified=False`。
- LLM 走 DeepSeek（`deepseek-flash`，推理模型）。**成本未统计**：该模型不在价目表里，
  报告显示"未统计"而不是 `$0.00`。
- SDK 装法（都无需 sudo）：Go 用官方 tarball 到 `~/.local/go`；Rust 用 rustup；
  .NET 用 `dotnet-install.sh` 到 `~/.dotnet`。`brew install go` 在本机**会失败**——
  brew 内部调用 `sandbox-exec`，被沙箱策略拦截。
- 沙箱会透传 `RUSTUP_HOME` / `CARGO_HOME` / `DOTNET_ROOT` 等工具链目录（否则隔离的 HOME
  让 rustup 找不到工具链）。代价是依赖缓存与宿主共享，工作区仍然隔离。
- 缺 `shellcheck` / `ripgrep` → shell 的 lint 与文本检索走可选/兜底路径。
- **测试数量取决于 PATH**：`tests/integration/test_language_templates.py` 对工具链不在 PATH 上的语言
  会自动 skip。本机全量是 330 passed / 1 skipped；干净环境（未把 Go/Rust/.NET 加入 PATH）是
  326 passed / 4 skipped。这不是回归，是同一套测试在不同环境下的如实表现。

## 路线图

M1 内核 ✅ → M2 工具与沙箱 ✅ → M3 Python 端到端 ✅ → M4 多语言 ✅ → M5 修复与审查闭环 ✅ → M6 评测与验收报告 ✅

后续方向（详见 [reports/ACCEPTANCE.md](reports/ACCEPTANCE.md) 第 5 节）：

1. **Docker 后端实跑** —— 从"防手滑"到"防恶意"的唯一路径
2. **并发评测 + 端口池** —— 把 21 分钟压到 10 分钟以内
3. **成本核算** —— 补模型价目，让预算控制不止有 token 维度
4. **embedding 记忆** —— 当前经验检索只支持签名精确匹配，跨语言迁移为零
