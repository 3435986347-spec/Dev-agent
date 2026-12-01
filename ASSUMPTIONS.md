# ASSUMPTIONS

> 规则：信息不足时先做合理假设并记在这里继续推进，不空等。
> 每条含 **假设 / 依据 / 若不成立的影响 / 何时验证 / 状态**。
> 状态：`active`（当前生效）｜`confirmed`（用户已确认）｜`revoked`（已推翻）

| # | 假设 | 依据 | 若不成立的影响 | 验证时点 | 状态 |
|---|---|---|---|---|---|
| A1 | 沙箱默认后端用 **Local 受限子进程**，Docker 后端同时实现但标 `unverified` | 本机 `docker` 命令不存在（已探测）+ 用户 2026-12-01 确认 | 若必须强隔离，M2 需延期到 Docker 就绪 | M2 开始时 | **confirmed** |
| A2 | M1–M2 用 **Mock/Replay Provider** 完成验证；M3 起接 **DeepSeek**（OpenAI 兼容） | 本机无任何密钥 + 用户确认选 DeepSeek | 若无密钥，M3 无法真跑，只能停在"内核+工具" | M3 开始前 | **confirmed** |
| A3 | 运行时声明 `requires-python >= 3.11`，**实跑版本钉死 CPython 3.12.14**（`.python-version` = 3.12） | M1 实测：`uv lock` 自动选中 3.12.14 而非探测到的 3.13.12；3.12 的 wheel 覆盖比 3.13 更稳 | 若必须支持 3.13，需重跑全量依赖与测试 | M1 已验，CI 时补 3.11 | **confirmed** |
| A4 | 仓库根路径含空格（`developer/coding agent`）可接受，用 `pathlib` + 显式引号处理 | 工作区已固定为该路径 | 若某工具链对空格敏感，需迁到无空格路径 | M2 专项测试 | active |
| A5 | 文档、提示词、CLI 输出用**中文**；代码标识符、日志字段、JSON key 用**英文** | 当前中文交互环境 | 无（纯风格约定） | 持续 | active |
| A6 | M4 实跑语言 = **TypeScript/Node 22** + **Java 17/Maven**；Go/Rust/C# 只写配置并标 `verified: false` | 本机 node/npm/java/mvn 齐备，go/cargo/dotnet 缺失（已探测）+ 用户确认 | 若你要求 M4 必须含 Go，则需先 `brew install go` | M4 开始前 | **confirmed** |
| A7 | 单机串行执行评测（10 核 / 16 GB），不并发 | 已探测硬件 | 并发可缩短评测时间，但引入端口/CPU 竞争与 flaky | M6 | active |
| A8 | 评测判定全部**离线可复现**：本地 stub 服务 + 固定端口池 8000-8099，不依赖公网 | 避免 flaky，且 CI 无网也能跑 | 若需真实第三方 API，评测将不稳定 | M6 | active |
| A9 | 默认 **非交互模式**（`--non-interactive`），策略 `ask` 降级为 `deny`；交互模式才真提问 | CI/自动化友好；避免长任务卡死等人 | 交互模式下体验差异需文档说明 | M1 | active |
| A10 | 默认预算：120 step / 1.5M token / 3600s / $3.0 / 连续失败 4 次 / 修复 3 轮 | 经验值，可被 CLI 覆盖 | 预算过低会让复杂任务 early stop；过高会烧钱 | M3 实测后调参 | active |
| A11 | SQL / Shell 视为"脚本类"：无 `build`，测试用 `sqlite3` 冒烟 + `bash -n`（shellcheck 缺失则 skip） | 本机 sqlite3 有、shellcheck 无 | 脚本类质量门偏弱 | M4 | active |
| A12 | 前端进度页零构建（原生 HTML + JS + SSE），不引 Node 构建链 | 需求只要"简单页面" | 若后续要复杂交互，需引入前端框架 | M6 | active |
| A13 | 不引入 Agent 框架（LangGraph/CrewAI/AutoGen），自研内核 | 需要显式状态机 + 事件溯源 + 多沙箱后端；框架控制流隐式，恢复与调试成本高 | 若后续要复杂多 Agent 协作，需自建更多编排逻辑 | M1 起 | **confirmed** |
| A14 | LLM 接入走 **OpenAI 兼容协议**（`/v1/chat/completions`），不绑定厂商 SDK | 兼容 DeepSeek/vLLM/Ollama/官方，换模型只改配置 | 若某厂商有专有特性（如 cache 控制），需单独适配 | M3 | active |
| A15 | 单任务产物落在 `runs/<run_id>/workspace/`，`runs/` 加入 `.gitignore` | 避免仓库膨胀；产物可单独打包 | 若需版本化产物，另建 `examples/` 目录 | M3 | active |
| A16 | 精确依赖版本在 M1 写入 `uv.lock` 并提交，M0 不写死版本号 | M0 阶段写死版本号等于编造，且未经验证 | 无 | M1 | active |
| A17 | pytest 的 `basetemp` 固定到工作区内的 `.pytest-tmp/` | 本机沙箱运行时禁止写 `/var/folders`，默认 tmp_path 会报 FileExistsError | 换到无此限制的环境时该配置仍可用，只是临时目录位置不同 | M1 已验 | **confirmed** |
| A18 | 中文全角标点触发 ruff 的 RUF001/002/003，在配置中整体关闭 | 573 条误报，逐条 noqa 不可维护 | 若将来混入西里尔/希腊字母混淆标识符，需靠代码审查兜底 | M1 已验 | **confirmed** |
| A17 | pytest 的 `basetemp` 固定到工作区内的 `.pytest-tmp/` | 本机沙箱运行时禁止写 `/var/folders`，默认 tmp_path 会报 FileExistsError | 换到无此限制的环境时该配置仍可用，只是临时目录位置不同 | M1 已验 | **confirmed** |
| A18 | 中文全角标点触发 ruff 的 RUF001/002/003，在配置中整体关闭 | 573 条误报，逐条 noqa 不可维护 | 若将来混入西里尔/希腊字母混淆标识符，需靠代码审查兜底 | M1 已验 | **confirmed** |

---

## 环境探测记录（2026-12-01，用于支撑上述假设）

```
OS        : macOS 27.2.1, arm64, 10 核 / 16 GB
Python    : 3.13.12 (另有 3.12 于 ~/.local/bin)
uv        : 0.13.10
Docker    : 未安装            ← 决定 A1
ripgrep   : 未安装            ← 决定"rg 优先 + Python 兜底"
Node/npm  : v22.22.2 / 10.9.7 ← 支撑 A6
Java/Mvn  : OpenJDK 17.0.20.1 / Maven 3.9.16 ← 支撑 A6
clang     : Apple clang 21.0.0
sqlite3   : 3.54.0
go/cargo/dotnet/shellcheck/gradle/cmake : 均缺失 ← 支撑 A6、A11
LLM 密钥   : OPENAI/DEEPSEEK/MOONSHOT/DASHSCOPE/AZURE 全部未设置 ← 决定 A2
PyPI      : 可达（HTTP 200，约 8s）
磁盘      : 可用 185 GB
```

---

## 用户已确认的决定（2026-12-01）

| 决定 | 结论 | 影响 |
|---|---|---|
| 模型端点 | **DeepSeek**（`https://api.deepseek.com/v1`，OpenAI 兼容） | `OpenAICompatProvider` 默认 base_url；密钥经 `DEVAGENT_LLM_API_KEY` 注入 |
| 沙箱默认后端 | **Local 兜底 + Docker 同写** | M2 以 Local 为验收对象；Docker 后端标 `unverified`，装 Docker 后零改动切换 |
| M4 语言 | **TypeScript + Java** | 本机工具链齐备，M4 无需额外安装 |
| M0 验收 | **批准，进入 M1** | 设计基线冻结，偏离需在 ARCHITECTURE 追加决策行 |

---

## M1 第 1 批已完成的实测事实（2026-12-01）

- `uv lock` 解析 **48** 个包，`uv sync --all-extras` 安装 **47** 个，全部成功。
- 锁定版本（节选，全量见 `uv.lock`）：
  `pydantic 2.14.4` / `httpx 0.29.0` / `tenacity 9.2.1` / `structlog 26.1.0` /
  `typer 0.29.3` / `rich 15.0.0` / `fastapi 0.165.0` / `uvicorn 0.55.0` /
  `pytest 9.2.0` / `pytest-asyncio 1.5.0` / `respx 0.23.1` / `ruff 0.17.6` /
  `mypy 2.4.1` / `playwright 1.65.2` / `tree-sitter 0.27.0`
- 运行时：`CPython 3.12.14`，已用 `.python-version`（`3.12`）钉死。
- 导入冒烟通过：`pydantic, httpx, structlog, typer, yaml, fastapi`。
- 注意：`pytest 9` / `mypy 2` / `starlette 1.x` 均为较新的大版本，M1 写测试与类型注解时以实测为准，不沿用旧版记忆。

---

## M2 已完成的实测事实（2026-12-01）

- `sandbox doctor`：local 可用、docker 不可用（`docker 命令不存在`）。
- 集成测试 34 passed / 1 skipped（docker 用例，原因写明）；全量 216 passed，覆盖率 78%。
- 超时：`sleep 30` 在 2s 内被 SIGTERM 杀掉（`exit=-15`），`pgrep` 无残留 → 进程组 kill 生效。
- 截断：5 万字符输出被裁到 12KB，带 `…（已省略 38001 字符）…` 标记。
- 环境隔离：父进程设置的 `DEVAGENT_TEST_SECRET` 在子进程中不可见。
- 路径含空格（仓库根就叫 `coding agent`）下，exec / fs / git 三个专项用例通过。
- 策略：`rm -rf` / `sudo` / 路径逃逸 / URL 装依赖 均被拦，且返回具体规则 id。

## M3 已完成的实测事实（2026-12-01）

- 模型：`deepseek-flash`（该端点的 `/models` 只列出 `deepseek-flash` 与 `deepseek-v4-pro`，
  原先默认的 `deepseek-chat` 不存在——这是查了才知道的，不能靠记忆）。
- `deepseek-flash` 是**推理模型**：响应含 `reasoning_content`，`usage.completion_tokens_details.reasoning_tokens`
  单次可达 7000+。这直接导致"输出被截断"，必须有截断专用重试通道。
- 端到端实测：CLI 计算器 18 步 / 16 次调用 / 94k tokens / done；
  FastAPI 待办 17 步 / 13 次调用 / 88k tokens / done。单次运行 6–10 分钟。
- 独立复核：22 与 21 个测试通过；HTTP CRUD 实测可用；git 6 次提交。
- 成本：`deepseek-flash` 不在价目表里 → 报告显示"未统计"，不显示 `$0.00`。

## M4 已完成的实测事实（2026-12-01）

- 本机补齐 SDK：Go 1.27.4（官方 tarball）、Rust 1.100.1（rustup）、.NET 8.0.428（dotnet-install.sh）。
  `brew install go` **失败**：brew 内部调用 `sandbox-exec`，被本机沙箱策略拦截 → 改用 tarball。
- 11 门语言的命令模板在最小真实项目上全部通过（install + build + test），无 skip。
- agent 实跑：TypeScript 库（9 测试、tsc 通过、4 次提交）与 Java Maven 项目（surefire 5 测试、5 次提交）。
- `node` 在 PATH 上有两个版本（workbuddy 自带 22.x 与 homebrew 26.x），探测取 PATH 上第一个；
  这不影响结果，但说明"版本号"依赖调用方的 PATH。

## M5 已完成的实测事实（2026-12-01）

- 预置任务仓库（3 个缺陷）修复前 5 failed / 4 passed，修复后 9 passed，`tests/` 零改动。
- 关键教训：**验收命令本身也要被验证**。第一版 `--task` 因为一次字符串替换静默失效，
  预置与基线提交都没发生，`git diff -- tests/` 比的是"模型改完 vs 模型改完"，于是空 diff 假通过。
  现在预置会校验 git 退出码，并把测试文件哈希写进 state。
- 策略升级的 `rollback` 档有集成测试覆盖（重复 4 次 → HEAD 回到绿点、任务重开）。

## M6 已完成的实测事实（2026-12-01）

- 6 个评测任务覆盖 5 门语言，**6/6 通过**，加权得分 1.00，总 695,965 tokens / 21 分 22 秒。
- 每个任务都过了"评测器独立重跑测试"这一关——不采信 agent 自述。
- 发现并修复：`provider_from_env` 会 pop 掉密钥，导致同进程第二个任务全部 skip
  （第一次评测 1 pass + 5 skip 就是这么来的）。密钥不进子进程靠的是沙箱环境白名单，不是 pop。
- 报告里的"模型"字段从留痕的 `response.model` 回填，不靠人工填写。

## 变更记录

| 日期 | 变更 |
|---|---|
| 2026-12-01 | M6：6 任务全通过；评测器放包内（evals/ 不可导入）；端口池未做（串行无需） |
| 2026-12-01 | M5：任务文件 + 基线提交 + 测试哈希闸门；回滚可审计 |
| 2026-12-01 | M4：11 门语言配置；SDK 用 tarball/rustup/dotnet-install 安装（brew 被沙箱拦） |
| 2026-12-01 | M3：模型确认为 deepseek-flash（推理模型）；成本价目未知，报告标注"未统计" |
| 2026-12-01 | M2：确认 local 后端可实跑、docker 未验证；`ask` 规则在非交互模式按拒绝处理 |
| 2026-12-01 | 初版 16 条假设；用户确认模型/沙箱/M4 语言三项决定，A1/A2/A3/A6/A13 置为 `confirmed`；A3 由 3.13 修正为 3.12.14（实测结果） |
