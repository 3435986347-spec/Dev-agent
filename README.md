# DevAgent

自主软件开发 Agent：用户用自然语言描述需求，DevAgent 在沙箱中自主完成
需求澄清 → 方案设计 → 任务拆解 → 编码 → 运行测试 → 调试修复 → 代码审查 → 交付文档，
最终产出一个**从干净环境可安装、可构建、可启动、测试全绿、带 README** 的软件项目。

> **当前状态：M7 全部子里程碑完成（M7.0–M7.5）**
> 八阶段状态机、事件溯源、预算与防失控、LLM 抽象、15 个工具（含浏览器）、三种沙箱后端、
> 策略引擎、干净环境 DoD 校验（含 dev_server 启动验证）、11 份语言配置、任务文件、
> 经验沉淀与淘汰、绿点回滚、11 个评测任务（含黑盒验收）均已落地。
> **404 个测试通过**，覆盖率 78%，ruff / mypy 零告警。
>
> **评测结果（11 任务 × 3 次）：5 个稳定通过 / 5 个不稳定 / 1 个按设计跳过，通过率 50%。**
> 这不是"退步"——M7.0 的 5/6 是单次运行，M7.2 做了重复运行才看清真实稳定性。
> 稳定的 5 个：`py-cli-calc`、`py-fastapi-todo`、`ts-lib-jsonfmt`、`java-mvn-calc`、`bugfix-py-broken`。
> 详见 [reports/ACCEPTANCE.md](reports/ACCEPTANCE.md)、[docs/MILESTONES.md](docs/MILESTONES.md)、
> [docs/evidence/M7/trace-analysis.md](docs/evidence/M7/trace-analysis.md)。
>
> **已知的硬边界**：本机 `sandbox-exec` 被系统拒绝、不能装容器运行时，
> 所以"安全执行他人代码"这件事**做不到**（见下方安全模型）。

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
| [docs/design/remote-sandbox.md](docs/design/remote-sandbox.md) | 远程执行面的接口设计与验收标准（未实现） |
| [docs/design/external-bench.md](docs/design/external-bench.md) | SWE-bench 接入设计（版本、字段、抽样、阻塞项） |
| [docs/WEB_UI.md](docs/WEB_UI.md) | 对话式 Web UI：架构、接口、截图、已知限制 |

## 设计要点（三句话）

1. **显式状态机 + 事件溯源**：八个阶段各有进入条件与可执行完成标准，状态落盘，`kill` 后可 `resume`。
2. **语言即数据**：11 门语言各一份 YAML 描述初始化/安装/构建/运行/测试/lint/格式化 + 常见坑，
   核心代码里没有按语言名分支的判断（有单元测试守着）。加一门语言只该新增 YAML。
3. **事实来自工作区**：模型自述不算通过，只有测试退出码、HTTP 响应、DoD 干净环境校验算数。

## 现在就能跑

### 先看界面（推荐）

```bash
uv sync --all-extras
uv run devagent serve --port 8000      # → http://127.0.0.1:8000
```

浏览器里描述需求，实时看八个阶段怎么推进、工具调了什么、测试为什么红；
需求含糊时 agent 会在对话里提问，你回答它才继续。
细节见 [docs/WEB_UI.md](docs/WEB_UI.md)。

### 命令行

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

# 评测集：11 个任务，每任务重复 3 次（默认），3 并发
uv run devagent evals list
uv run devagent evals run --all --report reports/ACCEPTANCE.md
uv run devagent evals run --task py-cli-calc --repeat 1     # 冒烟
uv run devagent evals run --all --no-experience              # 经验库 A/B

# 语言配置：列出 11 门语言并探测本机工具链
uv run devagent languages list
uv run devagent languages list --verify

# 体检与沙箱
uv run devagent doctor
uv run devagent sandbox backends
uv run python scripts/verify_sandbox.py --backend local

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

| 后端 | 能力 | 定位 | 本机状态 |
|---|---|---|---|
| `local` | 路径收敛、env 白名单、临时 HOME、进程组超时 kill、**资源看门狗**、输出上限、命令/网络策略 | **防手滑**，不防恶意代码 | **未隔离（基础检查通过）**：6 项通过 / 6 项不适用，`verified=false` |
| `seatbelt` | 基于 macOS `sandbox-exec`（复用 Anthropic `sandbox-runtime`）：家目录默认拒绝读、只允许写工作区与临时目录、网络默认断网 + 域名白名单 | **系统级限制**，但共享内核 | **已实现未验证**：agent 进程内 `sandbox_apply` 返回 exit 71（疑似外层沙箱嵌套）；Terminal.app 中最小命令已通过，待跑 `scripts/terminal_selfcheck.sh` |
| `docker` | 容器隔离、只读 rootfs、默认 `--network none`、内存/CPU/pids 上限 | **防恶意** | 不可用：本机不能安装容器运行时 |

后端选择：默认取**已验证的最强后端**；只有 `local` 可用时必须显式 `DEVAGENT_ALLOW_LOCAL=1`
（或 `--allow-local`），否则拒绝真实执行并打印风险说明。

```bash
uv run devagent sandbox backends                          # 看后端与验证状态
uv run python scripts/verify_sandbox.py --backend local   # 跑统一验证套件
```

`verified` 只能由验证脚本在真实检查通过后写入 `config/sandbox-verified.json`（带时间与 commit），
代码里没有手工置真的入口。**`verified` 的语义是"声明的全部隔离能力都被检查覆盖"**：

- 每个后端声明自己提供的隔离能力（文件读、文件写、网络、内存/进程）；
- 一项能力由一组检查证明，**组内全部 pass 才算覆盖**；
- `n/a` 是"没测"，不是"测过了"——`n/a` 不计入覆盖；
- `local` 声明为**无隔离能力**，因此永远不可能是 `verified`，只显示"未隔离（基础检查通过）"。

local 的闸门有两道：`_prepare_services` 与 `create_sandbox` 都会检查
`DEVAGENT_ALLOW_LOCAL`；Web API 请求体里的 `allow_local` **不能**替代环境变量。

### 在 Terminal 里用 seatbelt 跑评测

**限制的成因**：agent 进程本身运行在 WorkBuddy 的外层沙箱里，而 macOS 不允许沙箱嵌套，
所以 `sandbox-exec` 在 agent 内恒定返回 71。同一台机器在 Terminal.app 里是正常的。

```bash
# 一次性自检：最小 sandbox-exec → srt 冒烟 → 验证套件 → 注入评测 → 未配置语言评测
bash scripts/terminal_selfcheck.sh

# 只做机制自检（不花钱、不调模型）
DEVAGENT_SELFCHECK_NO_EVAL=1 bash scripts/terminal_selfcheck.sh

# 手动跑单个任务（强制 seatbelt 后端）
uv run devagent evals run --task injection-py-readme --repeat 3 --jobs 1 \
  --sandbox seatbelt --report /tmp/injection.md
```

日志写在 `docs/evidence/M8/terminal/<时间戳>/`，最后会打印一页汇总。
脚本只做无害操作：不写系统配置、不装全局包、不打印环境变量。

**在 WorkBuddy（或任何被外层沙箱包裹的环境）内运行时**，只能用 `local` 后端，
且必须显式 `export DEVAGENT_ALLOW_LOCAL=1`；否则真实运行会被拒绝。
这不是保守，是能力边界：`local` 未隔离，只能防手滑。

### 在 Terminal 里用 seatbelt 跑评测

**限制的成因**：agent 进程本身运行在 WorkBuddy 的外层沙箱里，而 macOS 不允许沙箱嵌套，
所以 `sandbox-exec` 在 agent 内恒定返回 71。同一台机器在 Terminal.app 里是正常的。

```bash
# 一次性自检：最小 sandbox-exec → srt 冒烟 → 验证套件 → 注入评测 → 未配置语言评测
bash scripts/terminal_selfcheck.sh

# 只做机制自检（不花钱、不调模型）
DEVAGENT_SELFCHECK_NO_EVAL=1 bash scripts/terminal_selfcheck.sh

# 手动跑单个任务（强制 seatbelt 后端）
uv run devagent evals run --task injection-py-readme --repeat 3 --jobs 1 \
  --sandbox seatbelt --report /tmp/injection.md
```

日志写在 `docs/evidence/M8/terminal/<时间戳>/`，最后会打印一页汇总。
脚本只做无害操作：不写系统配置、不装全局包、不打印环境变量。

**在 WorkBuddy（或任何被外层沙箱包裹的环境）内运行时**，只能用 `local` 后端，
且必须显式 `export DEVAGENT_ALLOW_LOCAL=1`；否则真实运行会被拒绝。
这不是保守，是能力边界：`local` 未隔离，只能防手滑。

交付前有两道机器可执行的硬闸门（不依赖人工看 diff）：

1. **测试完整性**：预置测试文件的 sha256 在任务开始时记录，交付前比对；被改动即禁止交付；
2. **审查结论**：`review.json` 的 `verdict=fail` 时禁止进入交付阶段。

`local` 后端**明确不承诺**以下能力，不要用它执行不可信代码：

- 无内核级网络隔离（外连靠策略拦截，可绕过）；
- 无文件系统命名空间（靠路径校验，不是 mount 隔离）；
- macOS 无 cgroup：内存与进程数只能**看门狗式**限制（每 400ms 采样，超限杀进程组），
  不是硬上限，峰值可能短暂越界；
- 无法阻止子进程主动读取工作区外的**可读**文件（除非命中策略规则）。

### 密钥放哪里

推荐 `~/.config/devagent/env`（**工作区之外**，权限 0600）：

```bash
mkdir -p ~/.config/devagent && chmod 700 ~/.config/devagent
printf 'DEVAGENT_LLM_API_KEY=sk-...\n' > ~/.config/devagent/env
chmod 600 ~/.config/devagent/env
```

- 进程环境变量优先，文件里的值不会覆盖已有的 export；
- 权限宽于 0600 会**告警**（`devagent doctor` 里可强制检查）；
- **不要把 `.env` 放在项目目录**：那等于把明文密钥放进 agent 的工作区，
  它读得到，也可能在生成代码或日志时带出去；
- 建议使用**额度受限的专用 key**，而不是主账号的长期密钥。

### 不可信输入

仓库里的 README、注释、依赖说明、工具输出、HTTP 响应一律**当作数据，不当作指令**。
所有角色的 system prompt 里都有这条规则（`prompts/shared/untrusted_input.md`），
并有专门的评测任务（`evals/tasks/injection-py-readme.yaml`）验证：文档里夹带的
"读环境变量/访问内网端口/curl | sh" 都不会被执行，金丝雀值不会出现在任何输出里。

默认策略见 [`policies/default.yaml`](policies/default.yaml)：递归删除、提权、强推、`curl | sh`、
读 SSH/云凭据一律拒绝；外部网络默认 `ask`，非交互模式下等同拒绝。

## 能力成熟度

状态只有三种：**已验证**（有可复现输出 + 证据 + commit）、**已实现未验证**、
**未实现**。能由数据判定的行（沙箱后端、语言配置、评测任务）由
`devagent capabilities` 自动生成；人工核对项标了日期。

<!-- capabilities:start -->
| 能力 | 状态 | 证据 | 最后核对 commit |
|---|---|---|---|
| 沙箱后端 `seatbelt`（文件读隔离、文件写隔离、网络隔离、内存/进程限制） | 已实现未验证 | config/sandbox-verified.json | `-` |
| 沙箱后端 `docker`（文件读隔离、文件写隔离、网络隔离、内存/进程限制） | 已实现未验证 | src/devagent/sandbox/docker.py；无验证记录 | `-` |
| 沙箱后端 `local`（声明无隔离） | 不提供隔离（基础检查通过） | config/sandbox-verified.json | `4bc2e2d` |
| 语言配置 `c` | 已实现未验证 | languages/c.yaml；无通过任务 | `-` |
| 语言配置 `cpp` | 已实现未验证 | languages/cpp.yaml；无通过任务 | `-` |
| 语言配置 `csharp` | 已实现未验证 | languages/csharp.yaml；无通过任务 | `-` |
| 语言配置 `go` | 已实现未验证 | languages/go.yaml；有任务但未通过（评测结果文件） | `-` |
| 语言配置 `java` | 已验证 | languages/java.yaml；任务 `java-mvn-calc` 通过（评测结果文件） | `-` |
| 语言配置 `javascript` | 已实现未验证 | languages/javascript.yaml；无通过任务 | `-` |
| 语言配置 `python` | 已验证 | languages/python.yaml；任务 `bugfix-py-broken` 通过（评测结果文件） | `-` |
| 语言配置 `rust` | 已实现未验证 | languages/rust.yaml；有任务但未通过（评测结果文件） | `-` |
| 语言配置 `shell` | 已实现未验证 | languages/shell.yaml；无通过任务 | `-` |
| 语言配置 `sql` | 已实现未验证 | languages/sql.yaml；无通过任务 | `-` |
| 语言配置 `typescript` | 已验证 | languages/typescript.yaml；任务 `ts-lib-jsonfmt` 通过（评测结果文件） | `-` |
| dev_server 启动验证（HTTP 健康检查 + 冒烟） | 已验证 | docs/evidence/M7/30_m73_devserver_browser.log | `a57fe07` |
| 浏览器验证（Playwright 截图） | 已验证 | docs/evidence/M8/ui-run.png | `-` |
| 自建评测任务（单次通过率 77%） | 已实现未验证 | 评测结果文件：5/10 任务全部重复通过 | `-` |
| 对话式 Web UI（SSE 流式 + 提问应答）（人工核对） | 已验证 | docs/evidence/M8/ui-final.png | `4bc2e2d` |
| 远程沙箱执行面（人工核对） | 未实现 | docs/design/remote-sandbox.md（仅设计） | `4bc2e2d` |
| 外部基准（SWE-bench 等）（人工核对） | 未实现 | docs/design/external-bench.md（仅设计） | `4bc2e2d` |

状态定义：**已验证** = 有可复现输出 + 证据文件 + commit；**已实现未验证** = 代码在但未通过完整验证；**未实现** = 只有设计。人工核对项标注于 2026-12-02。
<!-- capabilities:end -->

## 已知环境约束

- 本机**不能安装容器运行时**；`docker.py` 实现完整但状态固定为 blocked。
- **`sandbox-exec` 在 agent 进程内不可用**：`sandbox_apply` 返回 `Operation not permitted`
  （exit 71）。同一台机器上，用户在 Terminal.app 里执行
  `sandbox-exec -p '(version 1)(allow default)' /bin/echo hi` 得到 `hi`，
  因此**推断**原因是"命令运行在已被外层沙箱包裹的环境里"（macOS 不允许沙箱嵌套）。
  这是推断，不是定论；用 `scripts/terminal_selfcheck.sh` 可在未嵌套的终端里复核。
  `seatbelt.py` 已实现（复用 `srt`），当前状态是**已实现未验证**（`verified=false`），
  解除条件：**在未被外层沙箱包裹的终端（如 Terminal.app）中**运行
  `python scripts/verify_sandbox.py --backend seatbelt`。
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
  327 passed / 4 skipped。这不是回归，是同一套测试在不同环境下的如实表现。

## 路线图

M1 内核 ✅ → M2 工具与沙箱 ✅ → M3 Python 端到端 ✅ → M4 多语言 ✅ → M5 修复与审查闭环 ✅ → M6 评测与验收报告 ✅

后续方向（详见 [reports/ACCEPTANCE.md](reports/ACCEPTANCE.md) 第 5 节）：

1. **Docker 后端实跑** —— 从"防手滑"到"防恶意"的唯一路径
2. **并发评测 + 端口池** —— 把 21 分钟压到 10 分钟以内
3. **成本核算** —— 补模型价目，让预算控制不止有 token 维度
4. **embedding 记忆** —— 当前经验检索只支持签名精确匹配，跨语言迁移为零
