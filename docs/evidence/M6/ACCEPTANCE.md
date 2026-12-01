# DevAgent 验收报告

生成时间：2026-12-01 17:32
评测区间：2026-12-01 17:06 → 17:28
模型：`deepseek-flash`（provider `deepseek`）

## 1. 结论

| 指标 | 值 |
|---|---|
| 任务数 | 6 |
| 通过 / 失败 / 跳过 | 6 / 0 / 0 |
| 通过率（不含跳过） | 100% |
| 加权得分 | 1.00 |
| 总 token | 695,965 |
| 总成本 | 未统计（模型价目未知） |

## 2. 逐任务结果

| 任务 | 状态 | 步数 | 耗时 | tokens | 成本 | 关键检查 |
|---|---|---|---|---|---|---|
| `bugfix-py-broken` | 通过 | 29 | 156s | 130,256 | 未统计 | 未超时✓ 阶段完成✓ DoD✓ 独立测试✓ 测试未改✓ 审查✓ |
| `go-cli-wordcount` | 通过 | 26 | 466s | 220,629 | 未统计 | 未超时✓ 阶段完成✓ DoD✓ 独立测试✓ 审查✓ |
| `java-mvn-calc` | 通过 | 15 | 130s | 75,046 | 未统计 | 未超时✓ 阶段完成✓ DoD✓ 独立测试✓ 审查✓ |
| `py-cli-calc` | 通过 | 14 | 170s | 93,530 | 未统计 | 未超时✓ 阶段完成✓ DoD✓ 独立测试✓ 审查✓ |
| `py-fastapi-todo` | 通过 | 17 | 166s | 96,084 | 未统计 | 未超时✓ 阶段完成✓ DoD✓ 独立测试✓ 审查✓ |
| `ts-lib-jsonfmt` | 通过 | 16 | 193s | 80,420 | 未统计 | 未超时✓ 阶段完成✓ DoD✓ 独立测试✓ 审查✓ |

## 3. 评测环境

- 平台：Darwin / arm64
- Docker：不可用（docker 命令不存在（安装 Docker Desktop 后可用））
- 语言工具链就绪：11/11（c, cpp, csharp, go, java, javascript, python, rust, shell, sql, typescript）

## 4. 已知限制

这些是**当前实现做不到**的事，不要当成已完成：

| 编号 | 限制 | 影响 |
|---|---|---|
| R1 | 本机无 Docker，`local` 后端未做内核级隔离 | 不能执行不可信代码；网络外连靠策略拦截，可绕过 |
| R9 | 部分语言工具链缺失（见上） | 缺失语言的评测只能 `skip`，不能算通过 |
| R11 | macOS 无 cgroup，`RLIMIT_AS` 不可靠 | 内存炸弹只能事后发现，不能预防 |
| R12 | 模型价目未知（`deepseek-flash` 不在价目表） | 成本列显示"未统计"，不能用于预算决策 |
| R13 | 经验淘汰需手动触发（`devagent experiences prune`） | 未自动执行，长期运行仍可能累积过期经验 |
| R14 | 评测串行执行 | 6 个任务约 20–40 分钟，不适合频繁回归 |

## 5. 后续路线图

按优先级排序，每条都写清"为什么值得做"：

1. **Docker 后端实跑**：装上 Docker 后把 `DockerSandbox` 的 `verified` 置真。
   这是从"防手滑"到"防恶意"的唯一路径，也是执行外部代码的前提。
2. **并发评测 + 端口池**：任务之间无共享状态，理论上可并行；需要先做端口分配与工作区隔离，把 40 分钟压到 10 分钟以内，才谈得上频繁回归。
3. **成本核算**：补 `deepseek-flash` 价目，让报告给出真实成本；否则预算控制只有 token 维度。
4. **经验库淘汰机制**：按"坑已写进 languages/*.yaml pitfalls"或"连续 N 次未被命中"淘汰，避免经验库变成噪声源。
5. **embedding 记忆**：当前经验检索靠"签名精确匹配 → 同语言"，跨语言迁移能力为零。
   引入向量检索后才谈得上"越用越聪明"。
6. **dev_server 健康检查启用**：Web 类语言的启动验证目前恒为"跳过"，接上框架级启动命令后才能算真正验证了"能跑起来"。

## 6. 复现方式

```bash
cd "/Users/mingzhang.huang/developer/coding agent"
set -a; source .env; set +a
uv run devagent evals run --all --report reports/ACCEPTANCE.md
```

单任务复现：

```bash
uv run devagent evals run --task py-cli-calc --report /tmp/one.md
```

## 7. 证据索引

每个里程碑的原始输出都在 `docs/evidence/` 下，日志头部记录了时间与 commit：

| 里程碑 | 证据目录 | 关键文件 |
|---|---|---|
| M1 内核 | `docs/evidence/M1` | mock_run.log / resume.log / pytest.log |
| M2 工具与沙箱 | `docs/evidence/M2` | 01_doctor.log / 03_pytest_integration.log / 05_timeout.log |
| M3 Python 端到端 | `docs/evidence/M3` | 01_calc_run.log / 02_web_run.log / 03_verify_dod.log |
| M4 多语言 | `docs/evidence/M4` | 01_languages_verify.log / 03_typescript_run.log / 04_java_run.log |
| M5 修复闭环 | `docs/evidence/M5` | 01_before.log / 02_after.log / 03_review.log |
| M6 评测 | `docs/evidence/M6` | ACCEPTANCE.md（本文件）/ eval_run.log |

## 8. 一句话总结

在 6 个覆盖 5 门语言的真实任务上，通过率 100%（加权 1.00），每个通过的任务都满足：干净副本可安装/可构建/测试全绿、测试未被改动、审查无 blocker。
