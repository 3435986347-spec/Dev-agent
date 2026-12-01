# 语言配置核实表（11 门）

逐语言列出**实际执行过什么**，不写"应该能跑"。证据全部是带时间戳与 commit 的日志，
路径相对仓库根目录。

- 核对时间：2026-12-01
- 核对 commit：`ded9253`
- 三级验证的定义：
  1. **版本检测**：`devagent languages list --verify` 在**沙箱同款环境**（同一 env 白名单、
     隔离 HOME）里执行工具链的 `--version`，并要求退出码为 0；
  2. **最小项目**：在临时工作区建一个真实的最小项目，按语言配置依次执行
     `install` → `build` → `test`，任一步非零退出即判失败；
  3. **端到端任务**：模型从一句需求出发，在沙箱里从零产出项目，并过 DoD 与独立复核。

## 总表

| 语言 | 版本检测 | 最小项目 install/build/test | 端到端 agent 任务 | 证据 |
|---|---|---|---|---|
| c | ✅ | ✅ `make` + `make test` | 未执行 | `05_languages_verify.log`、`04_language_matrix.log` |
| cpp | ✅ | ✅ `make` + `make test` | 未执行 | 同上 |
| csharp | ✅ | ✅ `dotnet restore/build/test` | 未执行 | 同上 |
| go | ✅ | ✅ `go mod download/build/test` | ✅ `go-cli-wordcount`（通过） | 同上 + `docs/evidence/M6/eval_run.log` |
| java | ✅ | ✅ `mvn package/test` | ✅ `java-mvn-calc`（通过） | 同上 |
| javascript | ✅ | ✅ `npm ci/build/test` | 未执行 | 同上 |
| python | ✅ | ✅ `uv sync/build/test` | ✅ `py-cli-calc`、`py-fastapi-todo`、`bugfix-py-broken`（均通过） | 同上 |
| rust | ✅ | ✅ `cargo fetch/build/test` | 未执行 | 同上 |
| shell | ✅ | ✅ `bash -n` + `bash tests/run.sh` | 未执行 | 同上 |
| sql | ✅ | ✅ `sqlite3` 建表/查询 | 未执行 | 同上 |
| typescript | ✅ | ✅ `npm ci` + `tsc` + `vitest` | ✅ `ts-lib-jsonfmt`（通过） | 同上 |

汇总：**11/11 版本检测通过，11/11 最小项目通过，4/11 有端到端任务**。

## 逐语言说明

### c
- 工具链：`cc` 21.0.0（Apple clang）、`make` 3.81
- 最小项目：`Makefile` + `src/main.c`，`make` 编译、`make test` 运行二进制并 `grep -q ok`
- 未执行端到端：没有 C 语言评测任务。`languages/c.yaml` 的 `verified: true` 只代表前两级通过。

### cpp
- 工具链：`c++` 21.0.0、`make` 3.81
- 最小项目：`Makefile` + `src/main.cpp`，同上
- 未执行端到端。

### csharp
- 工具链：`dotnet` 8.0.428（`dotnet-install.sh` 装到 `~/.dotnet`，未用 sudo）
- 最小项目：`Fixture.csproj` + `Calc.cs` + xUnit 测试，`dotnet restore/build/test`
- 未执行端到端。
- 注意：`dotnet` 必须在含 `.csproj`/`.sln` 的目录执行，这条已写进 `languages/csharp.yaml` 的 pitfalls。

### go
- 工具链：`go` 1.27.4（官方 tarball 解到 `~/.local/go`）
- 最小项目：`go.mod` + `main.go` + `main_test.go`
- 端到端：`go-cli-wordcount`，M6 通过（26 步 / 466s / 220k tokens），
  M7.0 优化后复测通过（18 步 / 238s / 111k tokens，见 `trace-analysis.md`）

### java
- 工具链：`java` 17.0.20、`mvn` 3.9.16
- 最小项目：`pom.xml`（JUnit 5 + surefire 3.x）+ `Calc.java` + `CalcTest.java`
- 端到端：`java-mvn-calc`，M6 通过（surefire 6 个用例）
- 缺口：**没有 Spring Boot / HTTP 层**，见 `docs/evals-gap.md`

### javascript
- 工具链：`node` 26.8.2、`npm` 11.19.1
- 最小项目：`package.json` + `node --test`
- 未执行端到端。

### python
- 工具链：`python3` 3.13.12、`uv` 0.12.12
- 最小项目：`pyproject.toml`（hatchling）+ pytest
- 端到端：三个任务全部通过（CLI 计算器、FastAPI 待办、bugfix）
- 说明：`python.yaml` 是唯一配置了 `run` 套件的语言，但当前没有任务启用 dev_server 健康检查。

### rust
- 工具链：`cargo` 1.100.1（rustup 装到 `~/.cargo` + `~/.rustup`）
- 最小项目：`Cargo.toml` + `src/lib.rs` + 单元测试
- 未执行端到端。
- 注意：沙箱隔离 HOME 后 rustup 找不到工具链，必须透传 `RUSTUP_HOME`/`CARGO_HOME`。
  这条在 M4 踩过，已写进 `sandbox/limits.py` 的 `ENV_ALLOWLIST` 并在 `docs/MILESTONES.md` 记录。

### shell
- 工具链：`bash` 3.2.57
- 最小项目：脚本 + `tests/run.sh`，`bash -n` 做语法检查
- 未执行端到端。
- 缺口：本机没有 `shellcheck`，所以 shell 的 lint 走的是"命令不存在则跳过"的可选路径。

### sql
- 工具链：`sqlite3` 3.54.0、`python3` 3.13.12
- 最小项目：`schema.sql` + 查询脚本，用 `sqlite3` 执行
- 未执行端到端。

### typescript
- 工具链：`node` 26.8.2、`npm` 11.19.1
- 最小项目：`package.json` + `tsconfig.json` + `vitest`
- 端到端：`ts-lib-jsonfmt`，M6 通过（7 个用例、`tsc --noEmit` 通过）
- 缺口：**是纯函数库，不是前端组件**，见 `docs/evals-gap.md`

## 需要澄清的两件事

1. **"11/11 就绪"不等于"11/11 都测过端到端"**。
   就绪只说明工具链能在沙箱里跑起来；端到端只有 4 门语言有任务覆盖。
   报告里这两件事分开写（见 `reports/ACCEPTANCE.md` 第 3 节）。
2. **测试数量随 PATH 变化**。干净环境（未把 Go/Rust/.NET 加进 PATH）下，
   `test_language_templates.py` 会对这三门 skip，全量变成 327 passed / 4 skipped；
   本机（项目内 `.env` 里维护的 PATH 与 RUSTUP_HOME/CARGO_HOME/DOTNET_ROOT）是 330 passed / 1 skipped（只剩 Docker skip）。
   这是同一套测试在不同环境下的如实表现，不是回归。
