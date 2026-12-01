# 评测任务对照：现状 vs M0 要求

本文逐个核对 `evals/tasks/*.yaml` 与 M0 阶段提出的五类任务，说明**每个任务实际覆盖了什么**、
**与原要求差在哪**。结论只依据任务文件与 `runs/<id>/workspace` 的实际产物，
不引用任何"应该如此"的描述。

- 核对时间：2026-12-01
- 核对 commit：`ded9253`（M7.0 优化提交）
- 数据来源：`evals/tasks/*.yaml` + `evals/results/latest.json` + 各 run 的 `workspace/`

## 1. 总览

| M0 要求 | 对应任务 | 是否覆盖 | 差距等级 |
|---|---|---|---|
| Spring Boot REST 服务 | `java-mvn-calc`（替代） | **否** | 大 |
| 带前端的 FastAPI 待办应用 | `py-fastapi-todo` | **部分** | 中 |
| TypeScript 前端组件 | `ts-lib-jsonfmt`（替代） | **否** | 大 |
| Go 命令行工具 | `go-cli-wordcount` | **是** | 小 |
| 带 bug 项目修复 | `bugfix-py-broken` | **是** | 小 |
| （M0 未要求，额外补充）Python CLI | `py-cli-calc` | — | — |

一句话结论：**五类要求里只有两类被真正覆盖**（Go CLI、bug 修复）。另外三类中，
FastAPI 部分覆盖（有前端文件但没有浏览器级验证），Spring Boot 与 TS 前端组件
被"同语言的更简单形态"替代了。

## 2. 逐任务核对

### 2.1 `java-mvn-calc` — 覆盖的是"Java 库"，不是"Spring Boot REST 服务"

| 项 | 实际内容 |
|---|---|
| 需求 | 一个类 `com.example.calc.Calc`，静态方法 add/sub/mul/div，JUnit 5 测试 |
| 产物 | `pom.xml` + `Calc.java` + `CalcTest.java` + `README.md`（共 7 个文件，含 target 外） |
| 测试 | surefire 6 个用例 |
| 验证方式 | `mvn -q -B test` |

**差距**：

1. **没有 Web 层**：没有 `@RestController`、没有 `@SpringBootTest`、没有 MockMvc，
   HTTP 路径完全没被验证。原要求是"带参数校验和测试的 REST 服务"。
2. **没有依赖注入与启动**：Spring Boot 的核心价值是容器启动 + 自动配置，
   纯类库任务完全绕开了这一层。
3. **没有应用启动验证**：DoD 的 `run` 项在 Java 配置里未启用，
   连"服务能不能起来"都没有检查。

**为什么当时这样做**：M4 的目标是验证"语言管道"（install/build/test 能不能按配置跑通），
一个纯类库就能证伪大部分问题，成本最低。这个取舍在 M4 是合理的，
但它**不能**用来宣称"支持 Spring Boot REST 服务"。

### 2.2 `py-fastapi-todo` — 覆盖了 HTTP CRUD，前端只是"文件存在 + HTML 有元素"

| 项 | 实际内容 |
|---|---|
| 需求 | FastAPI `/items` 增删查改 + 一个静态页面能列出/添加/勾选 |
| 产物 | `app/main.py`、`app/store.py`、`static/index.html`、`tests/test_items.py`、README（8 个文件） |
| 测试 | 16 个用例，其中 `test_index_page_has_input_and_item_list` 断言首页 HTML 含输入框与列表 |
| 服务 | `app.mount("/static", StaticFiles(...))` + `GET /` 返回 `FileResponse` |

**差距**：

1. **前端交互没有被验证**：测试只断言 HTML 里有 `<input>` 和列表容器，
   页面里的 JS（点"添加"是否真的发请求、勾选是否真的 PATCH）**一行都没跑过**。
   浏览器级验证要等 M7.3 的 Playwright。
2. **"能跑起来"是跳过状态**：DoD 的 `run` 项对该任务恒为"跳过"，
   服务启动、健康检查、冒烟请求都没有纳入判定。M3 时做过一次手工 `curl` 验证
   （见 `docs/evidence/M3/`），但那不是评测的一部分，也不会在回归时重跑。
3. **存储是内存**：需求里允许内存，但与"带 SQLite 的完整应用"相比少了持久化路径。

### 2.3 `ts-lib-jsonfmt` — 覆盖的是"TS 纯函数库"，不是"前端组件"

| 项 | 实际内容 |
|---|---|
| 需求 | 导出 `formatJson(text: string): string`，vitest 至少 4 个用例 |
| 产物 | `src/*.ts` + `tests/*.test.ts` + `package.json` + `tsconfig.json` + README（8 个文件） |
| 测试 | 7 个用例 |
| 验证方式 | `npm test` + `./node_modules/.bin/tsc --noEmit` |

**差距**：

1. **没有 DOM、没有组件、没有浏览器**：不涉及 React/Vue/Svelte，不涉及渲染、
   事件、状态；连 jsdom 都没有。
2. **没有构建产物**：`tsc --noEmit` 只做类型检查，没有打包（vite/webpack），
   也没有验证产物能在浏览器里加载。
3. **任务被主动收敛过**：M4 时原任务带 CLI + 文件 IO + `--check`，
   模型反复在测试设计上翻车（固定端口起 HTTP server 导致 EADDRINUSE），
   为了让"语言管道"稳定通过而收敛成纯函数库。这个取舍记在 `docs/MILESTONES.md` 的偏差记录里，
   但**代价是 TS 前端能力完全没有被覆盖**。

### 2.4 `go-cli-wordcount` — 覆盖良好

| 项 | 实际内容 |
|---|---|
| 需求 | CLI 读文件输出行/词/字符数，支持 `-l/-w/-c`，`go test` 至少 4 个用例 |
| 产物 | `go.mod` + `main.go` + `counter.go` + `wc_test.go` + README（6 个文件） |
| 测试 | 11 个用例 |
| 验证方式 | `go test ./...` |

**差距（小）**：

- 只读文件，不读 stdin；没有 `-` 约定、没有管道用法。
- 没有跨平台/大文件/编码边界的用例。
- 这类差距属于"任务设计可以更丰富"，不影响"Go CLI 能端到端跑通"的结论。

### 2.5 `bugfix-py-broken` — 覆盖良好

| 项 | 实际内容 |
|---|---|
| 需求 | 修 `calc.py` 里 3 个缺陷，不许改 `tests/`，最后跑 pytest + 更新 README |
| 预置 | `pyproject.toml`、`calc.py`、`tests/test_calc.py`、`README.md`（4 个文件，提交一次基线） |
| 测试 | 9 个用例，修复前 5 failed / 4 passed |
| 保护 | `expect.protected_paths: ["tests"]`，评测前后比对哈希 |

**差距（小）**：

- 单文件模块，没有跨文件调用链、没有第三方依赖、没有并发/IO。
- 缺陷是"改错运算符/改错异常类型"这类局部错误，不涉及架构级理解。
- 不要求补回归测试（只要求原有测试通过），比真实 bugfix 少一环。

### 2.6 `py-cli-calc` — M0 未要求，作为基础产线保留

Python CLI 计算器，22 个测试。它不在 M0 的五类里，价值是"最基础的绿地路径"：
建包、装依赖、跑测试、跑 CLI。保留它没有坏处，但不能算作对五类要求的覆盖。

## 3. 共性差距（比单个任务更值得注意）

1. **没有黑盒验收测试**：所有判定都基于"agent 自己写的测试 + 评测器重跑同一套测试"。
   如果 agent 把测试写得很弱（例如只测 happy path），评测器重跑仍然是绿的。
   M7.2 要补的是"agent 看不到、由评测器在结束后放入并执行的验收测试"。
2. **没有多文件仓库**：六个任务里最大的产物是 16 个文件，且都是 agent 从零生成；
   没有"在 20–30 个文件的既有仓库里加功能"这种任务，也就没有验证
   "改一处不破坏别处"的能力。M7.2 的 `feature-in-repo-*` 补这一项。
3. **没有"需求含糊"的任务**：所有需求都写明了要什么、几个测试、哪些文件。
   真实场景里需求往往是含糊的，澄清阶段的价值从未被评测过。M7.2 的 `ambiguous-*` 补这一项。
4. **没有前端/浏览器验证**：见 2.2 与 2.3。M7.3 补。
5. **DoD 的 `run` 项从未真正生效**：所有任务的 `run` 都是"跳过"，
   所以"能启动"这一条在评测里是空的。M7.3 补。

## 4. 结论与后续动作

- **可以说**：DevAgent 在 Python / Go / Java / TypeScript 四门语言上，
  能从一句需求产出一个"干净副本可安装、可构建、测试全绿、有 README、有 git 历史"的小型项目。
- **不能说**：DevAgent 支持 Spring Boot REST 服务、支持 TypeScript 前端组件、
  支持带前端的完整 Web 应用。这三条目前**没有被验证过**。

后续补齐顺序（与 M7 计划一致）：

| 缺口 | 补齐方式 | 阶段 |
|---|---|---|
| Spring Boot REST | 新增 `java-springboot-rest`（含参数校验 + MockMvc） | M7.3 |
| TS 前端组件 | 新增 `ts-frontend-component`（浏览器验证交互） | M7.3 |
| FastAPI 前端交互 | `fullstack-todo`（SQLite + 浏览器 CRUD） | M7.3 |
| 黑盒验收测试 | 每个任务配 `acceptance/` 脚本，评测器在工作区外执行 | M7.2 |
| 多文件仓库加功能 | `feature-in-repo-*`（20–30 文件 + 现有测试哈希不变） | M7.2 |
| 含糊需求 | `ambiguous-*`（提问 ≤3 个，其余写 ASSUMPTIONS.md） | M7.2 |
