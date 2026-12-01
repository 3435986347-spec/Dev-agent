# DevAgent 架构设计（M0）

> 版本：v0.1-M0 ｜ 状态：**待确认**（确认后进入 M1，才写第一行业务代码）
> 目标读者：项目负责人（你）+ 后续实现者
> 本文档是 M1–M6 的唯一设计基线。任何偏离需在本文件"关键决策"表追加一行并说明理由。

---

## 0. 目录

1. [目标与非目标](#1-目标与非目标)
2. [技术选型与理由](#2-技术选型与理由)
3. [总体架构](#3-总体架构)
4. [主循环与状态机](#4-主循环与状态机)
5. [角色与结构化通信](#5-角色与结构化通信)
6. [接口定义](#6-接口定义)
7. [工具层](#7-工具层)
8. [沙箱与安全](#8-沙箱与安全)
9. [上下文与记忆](#9-上下文与记忆)
10. [多语言机制](#10-多语言机制)
11. [防失控与预算](#11-防失控与预算)
12. [可观测与回放](#12-可观测与回放)
13. [完成定义与 DoD 校验器](#13-完成定义与-dod-校验器)
14. [目录结构](#14-目录结构)
15. [评测体系](#15-评测体系)
16. [一次真实运行的数据流](#16-一次真实运行的数据流)
17. [里程碑摘要](#17-里程碑摘要)
18. [风险清单](#18-风险清单)

---

## 1. 目标与非目标

### 1.1 目标

给定一句自然语言需求，DevAgent 在沙箱中自主走完
`澄清 → 设计 → 规划 → 实现 → 验证 → 修复 → 审查 → 交付`，
产出一个**从干净环境可安装、可构建、可启动、测试全绿、带 README** 的软件项目。

支撑的软件形态：Web 全栈、后端 API/微服务、CLI 工具、脚本与数据处理、小程序（含后端）、桌面/移动端骨架。

一等语言（有配置 + 有评测）：Python、JavaScript、TypeScript、Java、Go、Rust、C、C++、C#、SQL、Shell。
其他语言走"探测 → 验证 → 沉淀配置"的兜底流程。

### 1.2 非目标（明确不做，避免范围蔓延）

| 不做 | 原因 |
|---|---|
| 通用聊天助手 / 多轮闲聊 | 只服务"交付软件"这一条主线 |
| 图形化 IDE 或代码编辑器 | 交付形态是 CLI + 进度页 |
| 训练/微调模型 | 只做推理侧编排 |
| 生产级多租户 SaaS（鉴权、计费、配额） | HTTP API 只做本机/内网单用户 |
| 移动端真机打包与签名 | 只产出项目骨架与可编译工程 |
| 完全无人值守地执行不可信代码（强隔离承诺） | 本机无 Docker，见 §8 威胁模型 |

### 1.3 设计原则（可检验，不是口号）

1. **状态可重建**：任何时刻删掉内存、只留 `runs/<id>/`，都能恢复到上一次 checkpoint。
2. **事实来自工作区**：模型说什么不算数，`git status` / 测试退出码 / HTTP 响应才算数。
3. **失败要留痕**：每次失败都落一条带归一化签名的 `error` 事件，用于"同一错误不重试超过 N 次"。
4. **语言即数据**：核心代码里不出现 `if language == "python"`。
5. **小步可回滚**：每个任务完成即 git commit，灾难时可 `git reset` 回到上一个绿点。

---

## 2. 技术选型与理由

### 2.1 选型表

| 关注点 | 选择 | 理由 | 被否决的备选 |
|---|---|---|---|
| 语言/运行时 | Python 3.11+（本机 3.13.12） | 需求指定；生态对 LLM/进程编排最顺 | Node（类型系统与子进程控制弱于 Python） |
| 环境与依赖 | **uv**（`pyproject.toml` + `uv.lock`） | 本机已装 0.13.10；解析快；lock 保证可复现；`uv run` 免手动激活 | pip+venv（慢、无锁）、poetry（本机未装） |
| 数据模型 | **Pydantic v2** | 一份模型同时产出校验、JSON Schema（给 LLM 的 function schema）、文档 | dataclass（无校验）、attrs（无 schema 导出） |
| HTTP 客户端 | **httpx**（async） | 原生 async；`respx` 可拦截做无网络单测 | requests（同步）、openai SDK（见下） |
| LLM 接入 | **自写 OpenAI 兼容客户端（httpx，约 120 行）** | 需要精确控制退避、超时、token 计量、错误分类；要兼容任意 `base_url`（DeepSeek/vLLM/Ollama/官方） | 官方 `openai` SDK：可行但把重试/计量/降级策略让给了库，且多端点兼容性有坑 |
| 重试 | **tenacity** | 成熟，退避策略可组合，比手写 while 更少 bug | 手写（易漏 jitter / 状态） |
| 日志 | **structlog**（JSON 输出） | 结构化上下文绑定（run_id/phase/step）天然适配事件流 | stdlib logging（需自己搭 formatter） |
| CLI | **typer + rich** | 子命令 + 参数校验 + 彩色表格，代码量小 | argparse（子命令繁琐）、click（typer 已是其上层） |
| HTTP API | **FastAPI + uvicorn** | 需求指定；Pydantic 同源；SSE 直接手写（约 30 行），不引额外库 | Flask（无 async）、sse-starlette（多一个依赖） |
| 测试 | **pytest + pytest-asyncio + respx + pytest-cov** | 标准组合；respx 让 LLM 调用完全离线可测 | unittest（样板多） |
| 质量门 | **ruff + mypy** | ruff 一站式替代 flake8/isort/black；mypy 对 core 严格 | 仅 ruff（类型漏洞无人管） |
| YAML | **PyYAML** | 语言配置与策略文件格式 | TOML（表达嵌套列表不直观） |
| 符号检索 | **stdlib `ast`（Python）+ tree-sitter（可选 extra）** | Python 零依赖精确；其他语言靠 tree-sitter，缺依赖时降级正则 | 只用正则（误报高）、LSP（要起语言服务器，重） |
| 文本检索 | **ripgrep 优先，纯 Python 兜底** | 本机无 `rg`，必须有兜底才不阻塞；有 rg 时快一个数量级 | 硬依赖 rg（本机装不了就死） |
| 浏览器验证 | **Playwright（可选 extra）** | E2E 需要真渲染；按需安装，不装则相关评测 skip 而非失败 | Selenium（驱动管理麻烦）、仅 HTTP 断言（测不到前端） |
| 沙箱 | **Docker（优先）/ 受限子进程（兜底）** | 本机无 Docker，必须双后端；接口统一，装 Docker 后零改动切换 | 只做 Docker（本机跑不起来）、只做子进程（有 Docker 的机器浪费隔离能力） |
| Agent 框架 | **不引入，自研精简内核（目标 ~2500 行）** | 需要显式可持久化状态机 + 事件溯源 + 多沙箱后端；框架的控制流是隐式的，恢复与调试成本更高 | LangGraph：图模型+checkpointer 很好，但把状态形状锁进它的抽象；CrewAI/AutoGen：角色编排强，状态机与预算控制弱；直接依赖 OpenHands：太重且与"自研内核"目标冲突 |
| 前端进度页 | **原生 HTML + JS + SSE，零构建** | 需求只要"简单页面"；不引 Node 构建链，`uv run devagent serve` 即开 | React+Vite（多一层构建与依赖） |

> 版本策略：M0 只定范围（`>=`），**精确版本在 M1 写入 `uv.lock` 并提交**。理由：现在写死版本号等于编造。

### 2.2 借鉴而不依赖

- **OpenHands**：借鉴 "Action/Observation + 运行时沙箱" 的边界划分（我们的 `Tool`/`ToolResult` 即此模型）。
- **Aider**：借鉴 "精确补丁编辑 + 仓库地图 + git 每步提交"。
- **SWE-agent**：借鉴 "观察结果截断与摘要、命令输出窗口化"。

只借鉴设计，不引依赖 —— 这些项目的抽象为各自场景服务，直接复用会把我们的状态机挤到边缘。

---

## 3. 总体架构

### 3.1 分层

```mermaid
flowchart TB
    subgraph L1["入口层"]
        CLI["CLI (typer)"]
        API["HTTP API (FastAPI)"]
        WEB["进度页 (HTML+SSE)"]
    end

    subgraph L2["编排层 core/"]
        MACH["状态机 Runner"]
        BUD["预算与防失控"]
        CTX["上下文构建器<br/>RepoMap + 滚动摘要"]
        EVT["事件总线<br/>events.jsonl"]
    end

    subgraph L3["认知层"]
        ROLE["角色注册表<br/>Orchestrator / Architect / Coder<br/>Tester / Debugger / Reviewer"]
        LLM["LLM Provider 抽象<br/>OpenAI 兼容 + Mock/Replay"]
    end

    subgraph L4["能力层"]
        TOOLS["Tool Registry<br/>14 个工具"]
        SBX["Sandbox<br/>Docker | Local"]
        LANG["Language Registry<br/>languages/*.yaml"]
        MEM["经验记忆<br/>experiences.jsonl"]
    end

    subgraph L5["持久化"]
        WS[("workspace/<br/>被开发项目")]
        RUNS[("runs/&lt;id&gt;/<br/>state / events / artifacts")]
    end

    L1 --> L2
    L2 --> L3
    L3 --> L4
    TOOLS --> SBX
    SBX --> WS
    L2 --> RUNS
    MEM -.-> CTX
    LANG -.-> TOOLS
```

**关键约束：依赖只允许自上而下。** 反向通信一律通过 `ToolResult` 或事件，不允许 L4 反过来调 L3（避免角色逻辑渗进工具）。

### 3.2 模块职责

| 模块 | 职责 | 不负责 |
|---|---|---|
| `core/machine.py` | 阶段转移、守卫、完成标准校验、checkpoint | 具体阶段做什么 |
| `core/phases/*.py` | 每个阶段一个 handler：构造提示、调角色、解析产出、判定完成 | 状态持久化 |
| `core/budget.py` | 步数/token/耗时/成本/连续失败/循环检测 | 具体降级动作（由 runner 决策） |
| `core/context.py` | 按阶段组装消息：系统提示 + 任务 + RepoMap + 摘要 + 最近观察 | 检索实现（委托 repomap/memory） |
| `core/events.py` | 追加事件、序号单调、崩溃安全（`fsync`） | 展示 |
| `llm/*` | 请求/响应模型、重试、计量、结构化输出修复 | 业务提示 |
| `roles/*` | 每角色的提示组装 + 输出 schema + 工具白名单 | 工具实现 |
| `tools/*` | 参数校验、策略检查、执行、截断、错误码映射 | 阶段决策 |
| `sandbox/*` | 启动/执行/文件传输/资源限制/清理 | 策略判定 |
| `lang/*` | 语言配置加载校验、工具链探测、未知语言沉淀 | 执行命令（由 tools 调 sandbox） |
| `server/*` `web/*` | 只读视图：状态、事件流、产物 | 任何写操作 |

---

## 4. 主循环与状态机

### 4.1 两层循环

**外层：阶段循环**（状态机驱动，可跨进程恢复）

```
while phase not in {DONE, FAILED, BLOCKED}:
    handler = HANDLERS[phase]
    ok, why = handler.can_enter(state)          # 进入条件
    if not ok: transition(FAILED or 上一阶段, why)
    outcome = await handler.run(state, ctx)     # 内部跑若干 step
    ok, why = handler.is_complete(state)        # 完成标准（可执行断言）
    if not ok:
        state.failure_streak += 1
        if 超阈值: transition(BLOCKED or FIX)
        continue                                # 同阶段重试，受预算约束
    checkpoint(state)
    transition(outcome.next_phase)              # 必须在转移表中
```

**内层：step 循环**（`Plan → Act → Observe → Reflect` 的具体落地）

```
1. decide    : 组装上下文 → LLM → 得到 tool_calls 或结构化输出
2. validate  : 参数按 Pydantic 校验；不合规 → 错误回灌，不执行
3. policy    : 路径/命令/网络策略检查 → allow / ask / deny
4. act       : 交给 Tool → Sandbox 执行
5. observe   : 结果截断（头 8KB + 尾 4KB，总上限 24KB）+ 一行摘要
6. reflect   : 追加到工作记忆；更新失败签名计数；检测循环
7. account   : 记 token/成本/耗时；预算检查；写事件
```

一个 step = 一次 decide。`max_steps` 统计 step，不是工具调用次数（一次 decide 可能并发多个工具）。

### 4.2 状态枚举与转移表

```mermaid
flowchart LR
    S((start)) --> CL["clarify"]
    CL --> DE["design"]
    DE --> PL["plan"]
    PL --> IM["implement"]
    IM --> VE["verify"]
    VE -->|全部通过| RE["review"]
    VE -->|有失败| FX["fix"]
    FX -->|修复完成| VE
    FX -->|超阈值| BK["blocked"]
    RE -->|verdict != fail| DL["deliver"]
    RE -->|verdict = fail| IM
    DL --> DN["done"]
    CL -.->|信息严重不足| BK
    DE -.->|设计不可行| BK
    IM -.->|预算/致命错误| FA["failed"]
    VE -.->|预算/致命错误| FA
```

| From | To | 守卫条件 |
|---|---|---|
| `clarify` | `design` | `spec.md` 四节齐全，未答问题已转假设 |
| `design` | `plan` | `design.json` 通过 schema；`design.md` 已渲染 |
| `plan` | `implement` | 任务 DAG 无环，每任务有验收命令 |
| `implement` | `verify` | 所有任务 done + build 退出码 0 + 冒烟成功 |
| `verify` | `review` | test/lint/e2e 全绿 |
| `verify` | `fix` | 存在失败项且 `fix_round < max_fix_rounds` |
| `fix` | `verify` | 已产生补丁且自测通过（或已回滚并换策略） |
| `fix` | `blocked` | `fix_round >= max_fix_rounds` 或同签名错误 ≥3 次 |
| `review` | `deliver` | verdict ∈ {pass, pass_with_nits} |
| `review` | `implement` | verdict = fail（带 findings 回到实现） |
| `deliver` | `done` | DoDChecker 全绿 |
| 任意 | `failed` | 预算耗尽 / 不可恢复异常 / 工作区指纹不一致 |
| 任意 | `blocked` | 需要人类决策（缺密钥、缺工具链、危险操作待确认） |

`failed` / `blocked` / `done` 为终态。`blocked` 允许 `devagent resume --unblock` 续跑（人工处理完阻塞项后）。

### 4.3 阶段完成标准（可执行断言，不是"感觉做完了"）

| 阶段 | 进入条件 | 完成标准 | 验证方式 |
|---|---|---|---|
| `clarify` | run 已创建 | `spec.md` 含 `## 目标 / ## 范围 / ## 验收标准 / ## 假设` 四节；提问 ≤3 且已答或已转假设 | 解析标题 + 计数 |
| `design` | spec 完整 | `design.json` 合法；含 stack、modules≥2、interfaces、test_plan、risks | Pydantic 校验 + 字段计数 |
| `plan` | design 通过 | `plan.json` 任务 ≥3；DAG 无环；每任务有 `acceptance` 命令 | 拓扑排序 + 字段非空 |
| `implement` | plan 有效 | 全部任务 `status=done`；语言配置的 `build` 退出码 0；`run` 冒烟通过 | 执行命令取退出码 |
| `verify` | 有可构建代码 | `test` 退出码 0；`lint` 退出码 0（warning 允许）；e2e 断言全绿 | 执行命令 + 解析报告 |
| `fix` | verify 有失败 | `failures == []` 或达到 `max_fix_rounds` | 失败清单长度 |
| `review` | verify 通过 | `review.json` 合法；无 `blocker` 级 finding | schema + 严重度过滤 |
| `deliver` | review 通过 | README 存在且含"安装/运行/测试"三节；DoDChecker 全绿 | 文件检查 + DoD 报告 |

### 4.4 持久化与恢复

```
runs/<run_id>/
  state.json          # 原子写：写 tmp → os.replace；含 workspace_fingerprint
  events.jsonl        # 只追加，每条 fsync；序号单调递增
  checkpoint.json     # 阶段边界的轻量快照（含 plan、failure 计数、预算用量）
  artifacts/
    spec.md  design.json  design.md  plan.json  review.json  dod.json  report.md
  prompts/            # 每次 LLM 调用的完整请求（脱敏后），用于回放与排错
  logs/agent.log      # 结构化日志（JSON lines）
```

**恢复流程** `devagent resume <run_id>`：

1. 读 `state.json`；若缺失，从 `events.jsonl` 重放到最后一条 `checkpoint` 重建（事件溯源兜底）。
2. 计算 `workspace_fingerprint`（`git rev-parse HEAD` + 脏文件哈希），与 state 比对：
   - 一致 → 直接续跑；
   - 不一致 → 打印差异，要求 `--force` 或 `--rewind`（`git stash` 后回退到记录点）。
3. 从当前阶段的 `can_enter` 重新校验，不信任 state 里的布尔值。

**为什么同时要 state.json 和 events.jsonl**：state 快（O(1) 恢复），events 全（可回放、可审计、可算指标）。两者冲突时以 events 为准并告警 —— 这样能发现状态机的 bug 而不是掩盖它。

---

## 5. 角色与结构化通信

### 5.1 角色表

| 角色 | 输入 | 输出（schema） | 可用工具 | 禁止 |
|---|---|---|---|---|
| Orchestrator | spec + 阶段 + 失败摘要 | `PhaseDirective`（下一步动作 + 理由） | 只读类（read/list/search/git status） | 直接改代码 |
| Architect | spec + 仓库现状 | `DesignDoc` | 只读 + docs_search + http_request | 写文件 |
| Planner | DesignDoc | `PlanDoc`（任务 DAG） | 只读 | 写文件 |
| Coder | 单个任务 + 相关文件片段 | `PatchPlan` | 全部写/执行类 | 跨任务批量改、改测试来"通过" |
| Tester | 变更 diff + 语言配置 | `TestReport` | test_run / shell / http / browser | 改业务代码 |
| Debugger | 失败输出 + 相关代码 + 历史尝试 | `RootCause`（假设+证据+修复方案） | 只读 + shell（只读命令） | 未给根因就改代码 |
| Reviewer | 全量 diff + spec + 测试报告 | `ReviewReport` | 只读 + git diff | 改代码 |

**同一模型 + 不同 system prompt** 实现，`temperature` 按角色区分（Architect/Reviewer 低温 0.2，Coder 0.3，Debugger 0.2）。

### 5.2 消息信封（所有角色统一）

```json
{
  "role": "coder",
  "phase": "implement",
  "task_id": "T2",
  "summary": "实现 /items CRUD 路由与内存存储",
  "actions": [{"tool": "fs_edit", "args_digest": "sha256:9f3a..."}],
  "artifacts": ["app/routers/items.py"],
  "assumptions": ["暂用内存存储，不做持久化"],
  "blockers": [],
  "confidence": 0.78
}
```

`actions` 只记摘要（工具名 + 参数哈希），完整参数在 `events.jsonl`，避免 schema 膨胀。

### 5.3 具体 schema 示例：`DesignDoc`

```json
{
  "stack": {"language": "python", "framework": "fastapi", "db": "sqlite", "frontend": "static"},
  "modules": [
    {"name": "api", "responsibility": "HTTP 路由与校验", "files": ["app/main.py", "app/routers/items.py"]},
    {"name": "store", "responsibility": "持久化", "files": ["app/store.py"]}
  ],
  "interfaces": [
    {"kind": "http", "spec": "GET /items -> 200 [{id,title,done}]"},
    {"kind": "python", "spec": "Store.list() -> list[Item]"}
  ],
  "test_plan": [
    {"level": "unit", "target": "store", "cases": ["创建后能查到", "删除后查不到"]},
    {"level": "e2e", "target": "/items", "cases": ["POST 后 GET 返回该条"]}
  ],
  "risks": [{"risk": "并发写 sqlite 锁", "mitigation": "单进程 + WAL"}],
  "open_questions": []
}
```

`roles/schemas.py` 用 Pydantic 定义上述模型，`model_json_schema()` 直接喂给 LLM 做结构化输出约束 —— **一份定义，三处复用**（校验 / 提示 / 文档）。

### 5.4 结构化输出的三层降级（这是稳定性的关键）

```
第 1 层  native tool calling（提供单函数 emit_result，schema 即角色 schema）
   ↓ 失败 / 模型不支持
第 2 层  response_format=json_object + 提示中内嵌 schema
   ↓ 失败
第 3 层  纯文本 → 提取首个平衡的 JSON 块 → 校验
   ↓ 仍失败
把 ValidationError（截断 800 字符）作为 user 消息回灌，重试（最多 3 次）
   ↓ 仍失败
拆分 schema（只要求必填子集）→ 最后才 BLOCKED 求助
```

每次降级都记一条 `llm_degraded` 事件，用于统计各模型稳定性。

---

## 6. 接口定义

以下为 M1 要落地的真实签名（`Protocol` 而非 ABC，便于测试替身）。

### 6.1 核心类型 `core/types.py`

```python
class Phase(StrEnum):
    CLARIFY = "clarify"; DESIGN = "design"; PLAN = "plan"
    IMPLEMENT = "implement"; VERIFY = "verify"; FIX = "fix"
    REVIEW = "review"; DELIVER = "deliver"
    DONE = "done"; FAILED = "failed"; BLOCKED = "blocked"

TERMINAL = {Phase.DONE, Phase.FAILED, Phase.BLOCKED}

class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: float = 0.0
    calls: int = 0

class Budget(BaseModel):
    max_steps: int = 120
    max_tokens: int = 1_500_000
    max_wall_clock_s: int = 3600
    max_cost_usd: float = 3.0
    max_consecutive_failures: int = 4
    max_phase_retries: int = 3
    max_fix_rounds: int = 3

class RunState(BaseModel):
    run_id: str
    requirement: str
    phase: Phase = Phase.CLARIFY
    step: int = 0
    budget: Budget
    usage: Usage = Usage()
    language: str | None = None
    plan: list[PlanTask] = []
    open_questions: list[Question] = []
    failure_streak: int = 0
    error_signatures: dict[str, int] = {}      # 归一化签名 -> 次数
    fix_round: int = 0
    dod: dict[str, bool] = {}
    workspace_fingerprint: str = ""
    created_at: datetime
    updated_at: datetime
```

### 6.2 状态机 `core/machine.py`

```python
class PhaseHandler(Protocol):
    phase: Phase
    async def can_enter(self, state: RunState, ctx: RunContext) -> GuardResult: ...
    async def run(self, state: RunState, ctx: RunContext) -> PhaseOutcome: ...
    async def is_complete(self, state: RunState, ctx: RunContext) -> GuardResult: ...

class GuardResult(BaseModel):
    ok: bool
    reason: str = ""
    hint: str = ""          # 回灌给模型的改进提示

class PhaseOutcome(BaseModel):
    next_phase: Phase
    summary: str
    artifacts: list[str] = []

class StateMachine:
    TRANSITIONS: dict[Phase, set[Phase]]
    async def step_phase(self, state: RunState) -> RunState: ...
    def transition(self, state: RunState, to: Phase, reason: str) -> RunState: ...
```

### 6.3 LLM 抽象 `llm/base.py`

```python
class Message(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None
    name: str | None = None

class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any]

class LLMRequest(BaseModel):
    messages: list[Message]
    tools: list[ToolSchema] | None = None
    response_schema: dict[str, Any] | None = None   # JSON Schema
    temperature: float = 0.2
    max_tokens: int = 4096
    stop: list[str] | None = None
    timeout_s: float = 120.0
    metadata: dict[str, str] = {}                   # run_id/phase/role，用于计量归因

class LLMResponse(BaseModel):
    text: str = ""
    tool_calls: list[ToolCall] = []
    finish_reason: str = "stop"
    usage: Usage
    model: str
    raw: dict[str, Any] | None = None

class LLMProvider(Protocol):
    name: str
    async def complete(self, req: LLMRequest) -> LLMResponse: ...
    async def stream(self, req: LLMRequest) -> AsyncIterator[LLMDelta]: ...
    def estimate_tokens(self, text: str) -> int: ...
```

实现清单：

| Provider | 用途 | 说明 |
|---|---|---|
| `OpenAICompatProvider` | 生产 | `base_url` + `api_key` 从环境变量读；支持 DeepSeek/vLLM/Ollama/官方 |
| `MockProvider` | 单测 | 按脚本返回预设响应，可注入"坏 JSON""超时""429" |
| `ReplayProvider` | 评测/回放 | 从 `runs/<id>/prompts/` 读历史响应，离线复现 |

**重试策略**：429/5xx/超时 → 指数退避（1s, 2s, 4s，jitter，上限 3 次）；4xx（除 429）不重试，直接分类报错。错误分类进 `ToolCode` 风格枚举，便于统计。

### 6.4 工具接口 `tools/base.py`

```python
class Danger(StrEnum):
    SAFE = "safe"; WRITE = "write"; EXEC = "exec"
    NETWORK = "network"; DESTRUCTIVE = "destructive"

class ToolCode(StrEnum):
    OK = "OK"; TIMEOUT = "TIMEOUT"; DENIED = "DENIED"
    INVALID_ARGS = "INVALID_ARGS"; NOT_FOUND = "NOT_FOUND"
    POLICY_BLOCKED = "POLICY_BLOCKED"; SANDBOX_ERROR = "SANDBOX_ERROR"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"; TRUNCATED = "TRUNCATED"; INTERNAL = "INTERNAL"

class ToolResult(BaseModel):
    ok: bool
    code: ToolCode = ToolCode.OK
    summary: str                      # 给模型看的一行结论，必填
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    data: dict[str, Any] = {}
    duration_ms: int = 0
    truncated: bool = False
    artifacts: list[str] = []         # 本次产生的文件（相对 workspace）

class Tool(Protocol):
    name: ClassVar[str]
    description: ClassVar[str]
    Args: ClassVar[type[BaseModel]]
    timeout_s: ClassVar[float]
    danger: ClassVar[Danger]
    async def __call__(self, args: BaseModel, ctx: ToolContext) -> ToolResult: ...

class ToolContext(BaseModel):
    run_id: str
    workspace: Path
    sandbox: Sandbox
    language: LanguageConfig | None
    policy: PolicyEngine
    events: EventSink
```

`ToolRegistry.openai_schema()` 由 `Args.model_json_schema()` 生成，需要做两件净化：
1. 去掉 `title`/`$defs` 里的冗余，把 `$ref` 内联（部分模型对 `$ref` 支持差）；
2. `Optional` 字段转成"不必须 + nullable"，避免模型强行编造。

### 6.5 沙箱接口 `sandbox/base.py`

```python
class ExecResult(BaseModel):
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False
    truncated: bool = False
    killed_by: str | None = None       # timeout | oom | signal

class Sandbox(Protocol):
    backend: str                        # "docker" | "local"
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def exec(self, cmd: str | list[str], *, cwd: str = ".",
                   timeout_s: float = 120, env: dict[str, str] | None = None,
                   stdin: str | None = None) -> ExecResult: ...
    async def put_file(self, rel: str, content: bytes) -> None: ...
    async def get_file(self, rel: str) -> bytes: ...
    async def list_dir(self, rel: str, depth: int = 2) -> list[FileEntry]: ...
    def host_path(self, rel: str) -> Path: ...
```

### 6.6 语言配置接口 `lang/models.py`

```python
class Cmd(BaseModel):
    cmd: str
    timeout_s: int = 300
    env: dict[str, str] = {}
    optional: bool = False              # optional 命令失败不阻塞

class BinarySpec(BaseModel):
    name: str
    version_cmd: str
    min_version: str | None = None
    install_hint: str = ""

class DevServerSpec(BaseModel):
    cmd: str
    port: int
    health_path: str = "/"
    ready_regex: str | None = None
    startup_timeout_s: int = 60

class LanguageConfig(BaseModel):
    id: str
    display_name: str
    detect: list[str]                   # glob，如 ["**/*.py", "pyproject.toml"]
    toolchain: list[BinarySpec]
    package_manager: str | None = None
    init: Cmd | None = None
    install: Cmd | None = None
    build: Cmd | None = None
    run: Cmd | None = None
    test: Cmd | None = None
    lint: Cmd | None = None
    format: Cmd | None = None
    dev_server: DevServerSpec | None = None
    layout: dict[str, str] = {}
    pitfalls: list[str] = []
    verified: bool = False
    verified_at: str | None = None
```

### 6.7 事件接口 `core/events.py`

```python
class EventKind(StrEnum):
    RUN_STARTED = "run_started"; PHASE_ENTERED = "phase_entered"
    LLM_CALL = "llm_call"; LLM_RESPONSE = "llm_response"; LLM_DEGRADED = "llm_degraded"
    TOOL_CALL = "tool_call"; TOOL_RESULT = "tool_result"
    DECISION = "decision"; CHECKPOINT = "checkpoint"; PHASE_EXITED = "phase_exited"
    HUMAN_QUESTION = "human_question"; HUMAN_ANSWER = "human_answer"
    ERROR = "error"; RUN_FINISHED = "run_finished"

class Event(BaseModel):
    seq: int
    ts: datetime
    run_id: str
    kind: EventKind
    phase: Phase
    step: int
    payload: dict[str, Any]              # 已脱敏：不含密钥、不含完整环境变量

class EventSink(Protocol):
    async def emit(self, kind: EventKind, payload: dict[str, Any]) -> Event: ...
    async def replay(self, run_id: str) -> Iterator[Event]: ...
```

---

## 7. 工具层

14 个工具，全部实现 `Tool` 协议。**统一规则**：参数 Pydantic 校验 → 策略检查 → 沙箱执行 → 截断 → `summary` 必填。

| # | 工具 | 关键参数 | 超时 | 危险级 | 实现要点 |
|---|---|---|---|---|---|
| 1 | `fs_read` | `path`, `start_line?`, `end_line?` | 10s | safe | 行号窗口；超 2000 行强制分页；返回 `sha256` 供后续编辑校验 |
| 2 | `fs_write` | `path`, `content`, `expected_sha256?` | 15s | write | **仅用于新建**；已存在则拒绝，逼模型用 `fs_edit` |
| 3 | `fs_edit` | `path`, `edits[{old,new,replace_all}]`, `expected_sha256?` | 15s | write | 主编辑路径；`old` 必须唯一匹配（否则报 `AMBIGUOUS_MATCH` 并回显候选行号）；支持多段顺序应用；应用前 `expected_sha256` 校验防陈旧写 |
| 4 | `fs_apply_diff` | `patch_text` | 15s | write | unified diff 解析 + 严格上下文；失败不落盘（先在内存验证全部 hunk） |
| 5 | `fs_list` | `path`, `depth`, `ignore?` | 10s | safe | 遵守 `.gitignore`；跳过 `node_modules/.venv/dist`；深度上限 4 |
| 6 | `search_text` | `pattern`, `glob?`, `max_results=50`, `context=2` | 30s | safe | `rg --json` 优先；无 rg 用 Python 兜底（同样遵守 ignore，跳过二进制与 >1MB 文件） |
| 7 | `search_symbol` | `name`, `kind?`, `lang?` | 30s | safe | Python 走 `ast`（函数/类/方法/常量）；其他语言 tree-sitter，缺依赖降级正则（标注 `degraded=true`） |
| 8 | `shell_exec` | `cmd`, `cwd?`, `timeout_s?`, `env?` | 120s | exec | 策略拦截 + 进程组 kill + 输出截断；`env` 只能追加白名单键 |
| 9 | `git` | `sub`, `args[]`, `message?` | 60s | write | 白名单子命令；`push --force` 直接 DENY；`commit` 自动带 `run_id` trailer |
| 10 | `pkg` | `manager`, `action`, `specs[]` | 600s | network | 只允许语言配置声明的 manager；默认 `--frozen`/`ci` 语义；记录 lock 文件变更 |
| 11 | `test_run` | `suite`(test/lint/format/build/run), `extra_args?` | 900s | exec | 命令来自语言配置，不拼接用户输入；解析常见报告格式（pytest json / junit xml / go test）为结构化 `failures` |
| 12 | `http_request` | `method`, `url`, `headers?`, `body?`, `timeout_s` | 60s | network | 默认只允许 `localhost/127.0.0.1`；外网需策略 allowlist；响应体截断 64KB |
| 13 | `browser` | `action`(goto/click/fill/screenshot/assert_text/console), `url?`, `selector?`, `text?` | 90s | network | Playwright；未安装则 `SKIPPED` 而非失败；截图存 `artifacts/` |
| 14 | `docs_search` | `query`, `source`(web/local) | 60s | network | 查官方文档优先域名 allowlist（如 `docs.python.org`、`pkg.go.dev`）；结果摘要进上下文，原文不落盘 |
| 15 | `ask_human` | `question`, `options?`, `blocking` | — | safe | 交互模式弹问；非交互模式转假设并记 `assumptions` |

> 表里 15 行是因为 `ask_human` 属于"通道"而非"能力"，计数按 14 个能力工具。

**为什么坚持 `fs_edit` 而不是整文件重写**：整写会让模型输出全文（token ×10）、丢失未提及的上下文、且无法审计"改了哪几行"。精确补丁 + sha 校验 + 唯一性检查，是长任务能稳定跑下去的前提。

---

## 8. 沙箱与安全

### 8.1 威胁模型（先说清楚防什么、不防什么）

| 威胁 | 是否防 | 手段 |
|---|---|---|
| Agent 误删/覆盖工作区外文件 | ✅ | PathGuard 路径收敛 + 策略拒绝列表 |
| Agent 执行 `rm -rf /` 类命令 | ✅ | 命令拒绝列表 + 需确认 |
| Agent 读取用户凭据（`~/.ssh`、`~/.aws`、keychain） | ✅ | 路径黑名单 + 子进程环境变量白名单（剥离所有 `*_KEY/*_TOKEN/*SECRET`） |
| 依赖投毒 / 供应链 | ⚠️ 部分 | lock 文件 + 只允许语言配置声明的 registry + 依赖 diff 需审查 |
| 恶意代码逃逸到宿主（Local 后端） | ❌ **不承诺** | 本机无 Docker；Local 后端只做"降低风险"，不做强隔离。**必须让用户知情** |
| 恶意代码逃逸到宿主（Docker 后端） | ✅ 基本 | 非 root、只读 rootfs、`--network none` 默认、资源上限、只挂载 workspace |

结论：**Local 后端定位是"防手滑"，Docker 后端定位是"防恶意"**。这个区别会写进 README 与验收报告，不含糊。

> 实现状态（M2）：`LocalSandbox` 已实跑验证（超时 kill、输出截断、env 隔离、路径逃逸）；
> `DockerSandbox` 代码完整但本机无 Docker，标记 `verified=False`，`probe()` 不可用时立即报错而非静默降级。

### 8.2 Docker 后端

```
docker run --rm -d \
  --name devagent-<run_id> \
  --network none \
  --memory 4g --memory-swap 4g --cpus 2 --pids-limit 512 \
  --read-only --tmpfs /tmp:rw,size=1g \
  -v <host_workspace>:/workspace:rw \
  -w /workspace \
  -e HOME=/tmp/home \
  --user 1000:1000 \
  devagent/sandbox-<lang>:latest
```

- 镜像按语言族提供（`base`、`python`、`node`、`jvm`、`go`、`rust`、`dotnet`），`docker/` 下 Dockerfile 版本化。
- 网络默认 `none`；需要装依赖时切到 `bridge` 并**限时**（`install` 阶段结束后立即断开，实现方式：同一容器 `docker network disconnect`）。
- `exec` 用 `docker exec` + 宿主侧 `asyncio.wait_for` 超时；超时后 `docker kill`。

### 8.3 Local 后端（本机实际会跑的那个）

```
临时 HOME: /tmp/devagent-<run_id>/home     （隔离缓存，路径无空格）
工作目录 : <workspace>                      （cwd 收敛）
环境变量 : PATH, HOME, TMPDIR, LANG, TERM 白名单；显式删除所有 *KEY*/*TOKEN*/*SECRET*/AWS_*/*SSH_*
资源限制 : preexec_fn 设 RLIMIT_CPU / RLIMIT_FSIZE / RLIMIT_NOFILE / RLIMIT_NPROC
           macOS 上 RLIMIT_AS 不可靠 → 靠 wall-clock 超时 + 输出上限 + pgroup kill 兜底
进程控制 : start_new_session=True；超时 os.killpg(SIGTERM) → 2s → SIGKILL
输出     : 头 8KB + 尾 4KB，超过 24KB 截断并置 truncated=True
```

已知弱点（写进报告，不粉饰）：
- 无内核级网络隔离 → 靠 `NetworkPolicy` 在工具层拦（能绕过，如直接 `curl`）。
- macOS 无 cgroup → 内存上限只能"事后发现"。
- 文件系统隔离靠路径校验，非 mount namespace。

### 8.4 策略引擎 `sandbox/policy.py`

```yaml
# policies/default.yaml
rules:
  - id: deny-rm-rf
    match: {kind: command, regex: '\brm\s+(-[a-zA-Z]*\s+)*-[a-zA-Z]*[rf]'}
    action: deny
    reason: 递归删除
  - id: ask-git-force-push
    match: {kind: command, regex: 'git\s+push\s+.*(--force|-f)\b'}
    action: deny
  - id: deny-write-outside
    match: {kind: path_write, outside_workspace: true}
    action: deny
  - id: deny-secrets
    match: {kind: path_read, regex: '(\.ssh/|\.aws/|\.config/gcloud|id_rsa|\.env\.local$)'}
    action: deny
  - id: ask-sudo
    match: {kind: command, regex: '\b(sudo|su|chown|chmod\s+777)\b'}
    action: ask
  - id: deny-curl-external
    match: {kind: network, not_host: ['localhost', '127.0.0.1', '::1']}
    action: ask
```

`action: ask` 在 `--non-interactive` 下等价于 `deny` 并记一条 `human_question`（不阻塞，模型看到 DENIED 会换路）。

### 8.5 密钥处理

- 唯一入口：`DEVAGENT_LLM_API_KEY`（或 `OPENAI_API_KEY`）等环境变量。
- 进程启动时读出到内存，**从 `os.environ` 中删除**（`del os.environ[k]`），避免子进程继承。
- 日志与事件的 `redact()` 过滤器：正则匹配 `sk-[A-Za-z0-9]{16,}`、`Bearer\s+\S+`、`AKIA[0-9A-Z]{16}` → 替换为 `***`。
- `runs/<id>/prompts/` 落盘前同样过 `redact()`，并有单测覆盖（`test_redaction.py`）。

---

## 9. 上下文与记忆

### 9.1 三件套

| 组件 | 内容 | 预算 |
|---|---|---|
| 系统提示 | 角色职责 + 输出 schema + 工具规则 + 禁止事项 | 固定 ~2K token |
| RepoMap | 目录树 + 每文件一行符号摘要 + 关键文件全文片段 | 动态，上限 8K token |
| 工作记忆 | 最近 N 条观察 + 滚动摘要（决策/失败/待办） | 上限 6K token |

### 9.2 RepoMap 构建

```
1. 遍历 workspace（遵守 .gitignore，跳过 vendor/构建产物/二进制）
2. 每文件提取符号摘要（Python: ast 的 def/class + docstring 首行；其他: tree-sitter 或正则）
3. 打分：被 import 次数 ×3 + 最近修改 ×2 + 路径权重（src/ > tests/ > docs/）+ 任务相关度（关键词命中）
4. 按分数降序填充，直到 token 预算；超预算的只留"路径 + 符号名列表"
5. 输出紧凑文本（不是 JSON —— JSON 的括号浪费 token）
```

示例输出形态：

```
src/app/main.py  [FastAPI app]  create_app(), lifespan()
src/app/store.py [store]        Store.list(), Store.add(), Store.delete()
tests/test_store.py             test_add(), test_delete()
```

**不塞全库**：Coder 阶段只给"当前任务涉及文件 + 其直接依赖 + 测试文件"，需要更多时让它用 `fs_read`/`search_*` 自己取。

### 9.3 滚动摘要

每 12 个 step 或上下文超过 70% 预算时触发：
- 输入：上一份摘要 + 新事件窗口
- 输出：`{decisions[], failures[{signature, attempts, abandoned}], todos[], facts[]}`
- 原文丢弃，摘要保留。摘要本身也限长（1.5K token）。

### 9.4 跨任务经验 `memory/experiences.jsonl`

```json
{"ts":"2026-12-01T12:40:00Z","lang":"python","task_kind":"web-api",
 "error_sig":"pytest:E   ModuleNotFoundError: No module named 'app'",
 "fix":"pyproject 未声明 src layout，需在 pytest.ini 加 pythonpath=src",
 "verified_by":"test_run:exit=0","hits":3}
```

检索：`(lang, error_sig 前缀, task_kind)` 打分，命中则作为"已知坑"注入上下文（≤3 条，每条 ≤120 字）。
写入时机：`fix` 阶段成功修复且 `verify` 复测通过 —— **只沉淀被验证过的经验**，不沉淀猜测。

---

## 10. 多语言机制

### 10.1 配置示例 `languages/python.yaml`

```yaml
id: python
display_name: Python
detect: ["**/*.py", "pyproject.toml", "requirements*.txt", "setup.py"]
toolchain:
  - {name: python3, version_cmd: "python3 --version", min_version: "3.11", install_hint: "brew install python@3.12"}
  - {name: uv, version_cmd: "uv --version", install_hint: "brew install uv"}
package_manager: uv
init:    {cmd: "uv init --no-readme .", optional: true}
install: {cmd: "uv sync", timeout_s: 600}
build:   {cmd: "uv build --wheel", optional: true}
run:     {cmd: "uv run python -m {module}", timeout_s: 30}
test:    {cmd: "uv run pytest -q", timeout_s: 600}
lint:    {cmd: "uv run ruff check .", timeout_s: 120}
format:  {cmd: "uv run ruff format .", timeout_s: 120}
dev_server:
  cmd: "uv run uvicorn app.main:app --host 127.0.0.1 --port {port}"
  port: 8000
  health_path: /health
  startup_timeout_s: 45
layout:
  src: "src/{package}/"
  tests: "tests/"
  entry: "src/{package}/__main__.py"
pitfalls:
  - "src layout 下 pytest 需配置 pythonpath，否则 ModuleNotFoundError"
  - "fastapi 的 TestClient 需要 httpx，不要漏依赖"
  - "uv 项目必须先 uv sync 才有 .venv"
verified: true
verified_at: "2026-12-01"
```

`{module}` / `{package}` / `{port}` 为受控占位符，只由 `LanguageRegistry` 填充，**不接受模型直接拼接命令**。

### 10.2 一等语言清单与验证状态

| id | 配置 | 本机工具链 | M4 验证 |
|---|---|---|---|
| `python` | ✅ | 3.13.12 + uv | M3 必过 |
| `javascript` | ✅ | node 22 + npm 10 | M4 |
| `typescript` | ✅ | node 22 + npm 10 + tsc | M4 |
| `java` | ✅ | JDK 17 + Maven 3.9 | M4 |
| `c` | ✅ | clang 21 | M4 备选 |
| `cpp` | ✅ | clang++ 21 | 配置齐全，验证按需 |
| `shell` | ✅ | bash/zsh；shellcheck 缺失 | 冒烟验证 |
| `sql` | ✅ | sqlite3 3.54 | 冒烟验证（建表+查询） |
| `go` | ✅ | **缺失** | 标记 `unverified`，`brew install go` 后转正 |
| `rust` | ✅ | **缺失** | 同上 |
| `csharp` | ✅ | **缺失**（无 dotnet） | 同上 |

诚实标注：**M4 实际能跑通的是 TypeScript/Node 与 Java**（本机齐备）。Go/Rust/C# 的配置会写，但 `verified: false`，`devagent languages verify` 会明确报 `toolchain missing`，不算通过。

### 10.3 未知语言兜底流程 `lang/probe.py`

```
1. 探测：按文件后缀/特征文件猜语言 → which 候选二进制 → 记录版本
2. 最小实验：在沙箱临时目录写 hello world → 跑 → 确认命令与退出码
3. 查文档：docs_search 查官方"getting started / test runner"页，抽取命令（引用来源 URL）
4. 草拟配置：生成 languages/_discovered/<id>.yaml，字段 verified=false，附 evidence（命令+输出）
5. 试跑：用草稿配置跑一次 hello world + 一个空测试
6. 沉淀：全部通过 → 提示人工确认后移动到 languages/<id>.yaml 并置 verified=true；失败 → 记 BLOCKED，附失败证据
```

关键：**第 4 步的 evidence 必须落盘**（`languages/_discovered/<id>.evidence.log`），否则等于编造。

---

## 11. 防失控与预算

| 机制 | 阈值（默认） | 触发动作 |
|---|---|---|
| 最大步数 | 120 step | `failed`，输出已完成的产物与卡点 |
| token 预算 | 1.5M | 先降级（缩 RepoMap、关历史），仍超则 `failed` |
| 成本预算 | $3.0/任务 | 同上 |
| 墙钟 | 3600s | `failed`，保留 checkpoint |
| 连续失败 | 4 次 | 强制换策略（见下） |
| 同签名错误 | 3 次 | 换策略；6 次 → `blocked` |
| 阶段重试 | 3 次 | 升级到 `blocked` |
| 修复轮次 | 3 轮 | `blocked` |
| 循环检测 | 最近 6 步内 (tool, args_digest) 重复 ≥3 | 注入"你在重复同一动作"提示 + 禁止该参数组合 1 轮 |

**"换策略"的具体动作**（不是空话，`core/budget.py` 里是一张有序表）：

1. 换角色视角：Debugger → 重新以 Architect 视角审视假设
2. 换工具路径：`fs_edit` 失败 → 改 `fs_apply_diff` → 改小步 `fs_write`
3. 缩小范围：把失败任务拆成 2 个子任务
4. 回滚重来：`git reset --hard <last_green>` 后换实现方案
5. 求助人类：`blocked` + 明确列出"我试过什么、为什么都不行"

---

## 12. 可观测与回放

### 12.1 每条事件的字段

`seq, ts, run_id, kind, phase, step, payload`（见 §6.7）。`payload` 中工具结果只存**摘要 + 截断后的前后 2KB**，完整输出存 `runs/<id>/logs/tool/<seq>.log`（避免 jsonl 爆掉）。

### 12.2 回放

```
devagent replay <run_id>            # 按 seq 打印：决策 → 工具 → 结果（彩色、可折叠）
devagent replay <run_id> --phase fix
devagent replay <run_id> --json     # 供外部分析
```

回放是**只读重放事件**，不重新调模型。要重新跑模型用 `ReplayProvider`（离线复现评测）。

### 12.3 单任务指标

`runs/<id>/artifacts/report.md` 与 `deliverable.json`：

```json
{"run_id":"...","status":"done","steps":47,"wall_clock_s":612,
 "tokens":{"prompt":812340,"completion":58210,"cached":120000},
 "cost_usd":0.42,"llm_calls":63,"tool_calls":129,
 "phases":{"clarify":{"steps":2},"implement":{"steps":21},"fix":{"steps":9}},
 "tests":{"passed":14,"failed":0},"dod":{"install":true,"build":true,"test":true,"run":true,"readme":true}}
```

---

## 13. 完成定义与 DoD 校验器

`devagent verify-dod <run_id>` 做**干净环境**验证（这是"能跑"与"我这台机器能跑"的分界线）：

```
1. 复制 workspace → /tmp/devagent-dod-<run_id>/（不含 .venv/node_modules/dist/.git）
2. 新建沙箱（Local 用临时 HOME；Docker 用干净容器，--network 允许装依赖但限时）
3. 按语言配置依次执行 install → build → test
4. 若有 dev_server：启动 → 轮询 health_path 直到 200（超时则失败）→ 抓一次响应体 → 停止
5. 检查 README.md 含"安装/运行/测试"三节
6. 写 artifacts/dod.json，全绿才允许 deliver → done
```

DoD 失败 → 回 `fix`，并把失败命令与输出作为根因输入。**不允许"本机能跑就算过"**。

---

## 14. 目录结构

```
coding agent/                      # 仓库根（注意：路径含空格，见 ASSUMPTIONS A4）
├── README.md                      # 安装 / 一键启动 / 用法 / 限制
├── ARCHITECTURE.md                # 本文件
├── ASSUMPTIONS.md
├── pyproject.toml  uv.lock
├── .env.example                   # 只列变量名，不含值
├── docs/
│   ├── MILESTONES.md              # 里程碑 + 验收命令 + 证据
│   ├── adr/                       # 关键决策记录（每个决策一个文件）
│   └── evidence/                  # 各里程碑验收输出留存
├── src/devagent/                  # ✅ = M1 已实现，其余为后续里程碑计划
│   ├── __init__.py  cli.py  errors.py  logging_setup.py        ✅
│   ├── core/
│   │   ├── types.py  state.py  events.py  budget.py            ✅
│   │   ├── machine.py  context.py  repomap.py  redact.py       ✅
│   │   ├── jsonschema.py  report.py  bootstrap.py              ✅
│   │   ├── memory.py  config.py                                （M5）
│   │   └── phases/  clarify design plan implement verify fix review deliver + common.py  ✅
│   ├── llm/
│   │   ├── base.py  openai_compat.py  mock.py  replay.py       ✅
│   │   ├── structured.py（含 LLMClient）  pricing.py  fixtures.py  ✅
│   ├── roles/
│   │   ├── registry.py  schemas.py                             ✅
│   ├── tools/
│   │   ├── base.py  registry.py  fs.py  dryrun.py              ✅
│   │   ├── search.py shell.py git.py pkg.py testrunner.py       ✅
│   │   ├── patch.py  http.py                                    ✅
│   │   ├── browser.py docs.py human.py                          （M4/M5）
│   ├── sandbox/  base.py docker.py local.py pathguard.py limits.py policy.py  ✅（docker 未实跑）
│   ├── lang/     registry.py models.py                          ✅（M4 补其余语言与 probe）
│   ├── server/   app.py sse.py                                 （M6）
│   └── web/      index.html app.js style.css                   （M6）
├── languages/   python.yaml javascript.yaml typescript.yaml java.yaml go.yaml rust.yaml c.yaml cpp.yaml csharp.yaml sql.yaml shell.yaml
├── policies/    default.yaml
├── prompts/
│   ├── shared/tool_rules.md  shared/output_rules.md
│   ├── orchestrator.md architect.md coder.md tester.md debugger.md reviewer.md
├── tests/
│   ├── unit/         # 无网络、无沙箱：Mock/Replay provider + FakeSandbox
│   └── integration/  # 真沙箱、真命令；docker 用例无 docker 时 skip
├── evals/
│   ├── tasks/        # 5+ 个 YAML 任务定义
│   ├── checks/       # 判定脚本（HTTP 断言、文件断言）
│   └── runner.py
├── docker/           # 沙箱镜像 Dockerfile
└── runs/             # 运行时产物（gitignore）
```

---

## 15. 评测体系

### 15.1 任务定义格式 `evals/tasks/*.yaml`

```yaml
id: py-fastapi-todo
language: python
prompt: |
  做一个待办事项 Web 应用：后端 FastAPI 提供 /items 的增删查改，
  前端一个静态页面能列出、添加、勾选完成；数据存 sqlite。
  要求带 pytest 测试，README 说明如何启动。
budget: {max_steps: 90, max_cost_usd: 2.0}
checks:
  - {type: command, cmd: "uv run pytest -q", expect_exit: 0, weight: 3}
  - {type: command, cmd: "uv run ruff check .", expect_exit: 0, weight: 1, optional: true}
  - {type: http, path: "/items", method: POST, body: '{"title":"x"}', expect_status: 200, weight: 2}
  - {type: http, path: "/items", method: GET, expect_body_regex: '"title"\\s*:\\s*"x"', weight: 2}
  - {type: file, path: "README.md", contains: ["安装", "测试"], weight: 1}
  - {type: dom, url: "/", assert_text: "待办", weight: 1, optional: true}
pass_threshold: 0.8
```

### 15.2 五个必做评测任务

| # | id | 语言 | 判定核心 | 目的 |
|---|---|---|---|---|
| 1 | `py-fastapi-todo` | Python | pytest 绿 + HTTP CRUD 断言 | 主链路端到端（M3 门槛） |
| 2 | `ts-express-items` | TypeScript | vitest 绿 + supertest 断言 | 验证非 Python 语言配置（M4） |
| 3 | `java-spring-rest` | Java | `mvn -q test` 绿 + `/health` 200 | 验证重工具链（M4） |
| 4 | `go-cli-hash` | Go | `go test ./...` 绿 + CLI 输出断言 | CLI 形态 + 无框架（工具链缺失时 skip 并记录） |
| 5 | `bugfix-py-broken` | Python | 修复前测试红、修复后绿 + 未改测试文件 | 调试闭环（M5） |
| 6（加分） | `sh-backup-script` | Shell | 脚本幂等 + `bash -n` 通过 | 脚本类形态 |

**第 5 个任务的特殊判定**：必须校验 `tests/` 下文件的 `git diff` 为空 —— 否则模型会改测试来"通过"，这是最典型的作弊路径。

### 15.3 评测执行

```
uv run devagent evals run --all --report reports/ACCEPTANCE.md
```
- 串行执行（本机 10C/16G，并发会互相抢端口与 CPU）；每任务独立 workspace 与端口（8000-8099 池）。
- 每个任务留存：`reports/<task_id>/run.log`、`events.jsonl`、`dod.json`、耗时/token/成本。
- 结果表：`通过/失败/skip(原因)` 三态，**skip 不算通过**，必须写明原因。

---

## 16. 一次真实运行的数据流

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户 (CLI)
    participant R as Runner 状态机
    participant C as Context 构建
    participant L as LLM Provider
    participant P as 策略引擎
    participant T as Tool + Sandbox
    participant W as workspace

    U->>R: devagent run "做一个待办应用"
    R->>R: 新建 state.json / events.jsonl
    loop 每个阶段 (clarify → ... → deliver)
        R->>C: build_context(phase, state)
        C-->>R: system + RepoMap + 摘要 + 最近观察
        R->>L: complete(messages, tools, schema)
        L-->>R: tool_calls / 结构化 JSON
        R->>P: check(path / command / network)
        alt 策略 deny
            P-->>R: DENIED
            R->>R: 事件记录 + 错误回灌模型
        else allow
            R->>T: 执行工具
            T->>W: 读 / 写 / 跑命令
            W-->>T: 结果
            T-->>R: ToolResult(截断 + summary)
        end
        R->>R: 记账 / 循环检测 / checkpoint
    end
    R->>U: deliverable.json + report.md + 项目目录
```

---

## 17. 里程碑摘要

详见 `docs/MILESTONES.md`（含逐条验收命令与预期输出）。

| 里程碑 | 内容 | 出口标准 |
|---|---|---|
| M0 | 本设计 + 假设 + 里程碑 | 你确认 |
| M1 | 内核：状态机 / LLM 抽象 / 工具接口 / 事件日志 / 预算 | 单测绿；mock 下走完全流程；kill 后能 resume |
| M2 | 工具层 + 沙箱（Local 必过，Docker 待环境） | 集成测试绿；越界写入被拒；超时被 kill |
| M3 | Python 端到端 | `py-fastapi-todo` 评测通过 + DoD 全绿 |
| M4 | 多语言（TS + Java 实跑） | 两个非 Python 项目跑通；`languages verify` 如实报告缺失工具链 |
| M5 | 调试修复 + 代码审查闭环 | `bugfix-py-broken` 通过且未改测试；review.json 合法 |
| M6 | 评测集 + 验收报告 | ≥5 任务结果 + ACCEPTANCE.md |

> 各里程碑的实际范围、与设计的偏差、已知缺口，都记在 `docs/MILESTONES.md` 对应小节末尾，
> 不在本文件里重复维护（避免两处说法不一致）。

---

## 18. 风险清单

| # | 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|---|
| R1 | **本机无 Docker** → 隔离能力弱于设计目标 | 高 | 中 | 双后端；Local 定位"防手滑"并在 README/报告明确声明；装 Docker 后零改动切换 |
| R2 | **无 LLM 密钥** → M3 无法真跑 | 高 | 高 | Mock/Replay provider 让 M1–M2 完全可测；M3 前需注入密钥（见待确认事项） |
| R3 | LLM 结构化输出不稳（坏 JSON、乱调工具） | 高 | 中 | 三层降级 + 校验回灌 + schema 拆分 + 降级事件统计 |
| R4 | 长任务上下文爆炸 / 成本失控 | 中 | 高 | RepoMap 裁剪 + 滚动摘要 + 检索式取文件 + 硬预算早停 |
| R5 | 评测 flaky（端口占用、启动慢、网络） | 中 | 中 | 固定端口池 + 本地 stub 服务 + 启动重试 ≤2 + 明确 skip 原因 |
| R6 | 模型"改测试骗通过" | 中 | 高 | `bugfix` 任务校验 `tests/` diff 为空；Reviewer 专门检查测试改动 |
| R7 | 沙箱逃逸 / 误删用户文件 | 低 | 高 | PathGuard + 拒绝列表 + 每任务 git 快照；Local 后端明确不承诺强隔离 |
| R8 | 依赖漂移导致"昨天能跑今天不能" | 中 | 中 | `uv.lock` + 语言配置锁版本 + 评测记录依赖快照 |
| R9 | 缺 go/rust/dotnet 工具链 | 高 | 低 | 配置照写并标 `verified: false`；probe 给安装提示；评测 skip 且计入报告 |
| R10 | 路径含空格（`coding agent`） | 中 | 低 | 全部 `pathlib` + 命令引号；沙箱 HOME 用无空格临时目录；Docker `-v` 加引号；M2 加一条专项测试 |
| R11 | macOS `RLIMIT_AS` 无效 → 内存失控 | 中 | 中 | wall-clock 超时 + 输出上限 + pgroup kill 兜底；文档标注限制 |
| R12 | 单任务 90+ 步导致 20 分钟以上 | 中 | 中 | 阶段级超时 + 每阶段 token 上限 + 进度页可见；长任务可 `--resume` |
| R13 | Playwright 浏览器未下载 → E2E 失效 | 中 | 低 | 浏览器类检查标 `optional`；缺失则 skip 并提示 `playwright install` |

---

## 19. 待确认事项（阻塞 M1 的三个决定）

1. **模型接入**：用哪家、`base_url`、模型名、密钥怎么给（环境变量名）。
2. **沙箱默认后端**：接受 Local 兜底（隔离弱但今天就能跑），还是先等你装 Docker Desktop。
3. **M4 的两门语言**：按本机条件选 TypeScript + Java（推荐），还是你更想先看 Go/Rust（需 `brew install go` / `rustup`）。

答案会写回 `ASSUMPTIONS.md` 并作为 M1 的输入。
