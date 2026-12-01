# 轨迹分析：go-cli-wordcount 与 bugfix-py-broken

分析对象是 M6 评测里最贵的两个任务。所有数字来自 run 目录里的 `events.jsonl`、
`prompts/*.json`（每次模型调用的请求/响应/耗时）与 `state.json`，不是估算。

- 分析时间：2026-12-01
- 分析时的 commit：`ded9253`
- 旧 run：`20261201-170932-e128`（go）、`20261201-170656-fa8c`（bugfix）
- 新 run：`20261201-181028-9ace`（go）、`20261201-180926-6e8c`（bugfix）

## 1. 结论先说

| 任务 | 步数 | 耗时 | tokens | LLM 调用 | 主因 |
|---|---|---|---|---|---|
| go（旧） | 26 | 466s | 220,629 | 25 | 失败信息为空导致盲改 + 审查空转重跑全部任务 |
| go（新） | 18 | 238s | 110,756 | 17 | — |
| bugfix（旧） | 29 | 156s | 130,256 | 24 | 审查器拿不到 diff，连续 3 轮以"无法确认"判 fail |
| bugfix（新） | 11 | 60s | 46,281 | 9 | — |

**时间几乎全在等模型**：go 的 466s 里有 433s（93%）是 LLM 调用耗时，bugfix 是 133s / 156s（85%）。
所以"优化"只能是"减少调用次数、减少每次输出量"，优化工具执行是没用的。

## 2. go-cli-wordcount（旧：466s / 220,629 tokens / 26 步）

### 2.1 时间构成

| 指标 | 值 |
|---|---|
| LLM 调用 | 25 次，合计 433s |
| 单次耗时 | 中位 15.3s，最长 48.7s |
| 输出速率 | 约 200 tok/s（稳定，说明不是网络问题） |
| 工具执行 | 剩余 33s（git 13 次、fs_write 21 次、fs_edit 9 次、test_run 13 次） |

### 2.2 低效模式一：失败信息为空，调试器盲改两轮

`go test ./...` 第一次失败时，工具返回的摘要是：

```
test 失败（退出码 1）：test
```

`failures[0].message` 是空字符串。原因：`test_run` 的失败解析优先认 pytest 的
`FAILED path::test - msg`，退化成"找含 Error/assert/FAILED 的行"。
而 Go 的失败输出是：

```
--- FAIL: TestBinaryFullOutput (0.00s)
    wc_test.go:31: expected 2 lines, got 3
FAIL
```

既没有 `FAILED` 也不是 `Error`，于是只剩退出码。

后果：调试器连续两轮在零信息条件下猜根因（"缺 go.mod"、"测试资产缺失"），
第二轮它自己都写出来了：

> 首要根因不在被测代码，而在失败信息的采集链路：`go test ./...` 的 stdout/stderr
> 没有被保留，只剩退出码，因此"断言失败"和"编译失败"这两类完全不同的根因在当前记录里
> 不可区分；前两轮修复在零信息条件下盲改。

这是**框架缺陷伪装成模型能力问题**的典型案例。

### 2.3 低效模式二：审查器拿不到 diff，判 fail 后重跑全部任务

`prompts/reviewer.md` 写着输入包含"完整 diff（相对上一个绿点）"，
但 `review.py` 实际只传了 `spec.md` / `design.md` / `verify.json` / 任务状态 / 仓库地图
（文件列表）。审查器看不到任何代码内容。

旧 go run 的审查结果是 `fail` → `_reopen_tasks` 把 6 个任务全部重开 →
implement 又完整跑了一遍 6 个任务（其中多数产出 `task_no_change`）。
证据：`task_done` 事件 12 次（正常应为 6 次），LLM 调用里 6 次是纯浪费。

### 2.4 低效模式三：同一 step 内重复写同一文件

旧 run 里有 8 次"同一个 step 内对同一路径写两次"（step 20、23 各有两次 `fs_write wc_test.go`）。
来源是模型在一个 `PatchPlan` 里把同一文件列了两遍，`apply_patch_plan` 逐条执行、不做去重。
浪费的是工具调用与事件噪声，不是模型时间，优先级低于前两条。

### 2.5 输出体量

| 指标 | 旧 | 新 |
|---|---|---|
| 平均 completion tokens | 3,538 | 2,352 |
| 最大 completion tokens | 9,604 | 4,504 |

单次 9.6k 输出意味着模型在整文件重写（`content` 而非 `edits`），这直接决定了单次调用要 48.7s。

## 3. bugfix-py-broken（旧：156s / 130,256 tokens / 29 步）

### 3.1 时间构成

24 次 LLM 调用合计 133s（85%），工具执行 23s（git 17 次、fs_edit 8 次、test_run 13 次）。

### 3.2 低效模式一：审查器以"无法确认"判 fail，连续 3 轮

旧 run 的 `review_findings.md` 原文（第一轮 blocker）：

> 测试报告显示 build/test 两条命令均通过、0 failed，但本次审查输入里没有任何 diff
> 或 calc.py / tests / README 的文件内容，无法核实三项实现是否真的落地、tests/ 是否被动过，
> 按规则不能在无 diff 情况下给出可交付结论。

第二轮、第三轮完全相同——因为**输入完全没变**：三次调用的 `prompt_tokens` 都是 4316，
一字不差。第四轮变成 `pass_with_nits`，纯粹是采样随机性，不是修复生效。

每一轮 fail 都会把 4 个任务重新打开，于是 5 个任务被完整重做了 4 遍。
这就是 24 次调用里绝大部分的来源。

### 3.3 低效模式二：空错误 + 无意义重试

`git commit` 失败 6 次，错误信息是：

```
git commit 失败（退出码 1）：
```

冒号后面是空的。原因：git 把 "nothing to commit, working tree clean" 写到 **stdout**，
而工具只取 `stderr`。这类提交来自"全量回归并确认 tests/ 未被改动"这种**本就不改文件**的任务，
本来就不该算失败。

## 4. 已做的优化（都可回滚，都有回归测试）

| # | 改动 | 位置 | 针对 |
|---|---|---|---|
| 1 | 解析不出结构化失败时，回退到输出尾部（12 行 / 900 字符）；摘要直接给首行错误 | `tools/testrunner.py` `_tail` / `_parse_failures` | 2.2 |
| 2 | 审查器真正收到**变更文件内容**（`git diff --name-only` + 文件片段）与**上一轮 blocker 列表**；提示词增加"复审规则：已修复的不要再报" | `core/phases/review.py`、`prompts/reviewer.md` | 2.3 / 3.2 |
| 3 | git 失败信息取 `stderr` 或 `stdout`；`nothing to commit` 视为"跳过"而非失败 | `tools/git.py` | 3.3 |

回归测试：

- `tests/integration/test_tools_real.py::test_test_run_failure_keeps_output_when_unparsable`
- `tests/integration/test_tools_real.py::test_git_commit_without_changes_is_not_an_error`
- `tests/unit/test_eval_runner.py::test_summary_does_not_claim_protected_check_when_absent` 等报告口径测试

## 5. 复测对比

同一批任务、同一模型（`deepseek-flash`）、同一参数（`--max-steps 60 --budget-cost 1.5`）重跑：

| 任务 | 指标 | 旧 | 新 | 变化 |
|---|---|---|---|---|
| go-cli-wordcount | 步数 | 26 | 18 | −31% |
| | 耗时 | 466s | 238s | −49% |
| | tokens | 220,629 | 110,756 | −50% |
| | LLM 调用 | 25 | 17 | −32% |
| | 审查轮次 | 2（1 次 fail） | 1 | −1 轮 |
| | 重复写同一文件 | 8 | 1 | −88% |
| bugfix-py-broken | 步数 | 29 | 11 | −62% |
| | 耗时 | 156s | 60s | −61% |
| | tokens | 130,256 | 46,281 | −64% |
| | LLM 调用 | 24 | 9 | −63% |
| | 审查轮次 | 4（3 次 fail） | 1 | −3 轮 |
| | 错误事件 | 6 | 0 | −100% |

两者仍然 `pass`，且检查项没有减少（DoD、独立测试、审查都还在）。

### 归因

- **bugfix 的 63% 降幅几乎全部来自审查轮次 4→1**：每减少一轮就少 5 次实现调用 + 1 次审查调用。
  这不是"审查变松"——新审查器给出的是两条**具体**的 nit（docstring 过时、lint 环境缺 ruff），
  而旧审查器给的是"没给我 diff，无法确认"。旧审查器不是严格，是**缺证据**。
- **go 的 50% 降幅来自两处**：审查轮次 2→1（省 6 次调用），
  以及失败信息带上 `--- FAIL: TestBinaryFullOutput` 后修复从"盲改 2 轮"变成"有依据的 2 轮"
  （第二轮直接定位到"e2e 期望值与 testdata 实际内容不符"）。
  第二轮仍然存在，但它是**真实的两步定位**，不是空转。

### 局限性（必须说清楚）

1. **单次运行对比，不是统计结论**。模型采样有随机性，±20% 的波动是正常的；
   本文两个任务的降幅（49% / 61%）超出这个量级，且根因能在事件流里逐条对上，
   所以我认为结论成立，但**没有**做重复实验。M7.2 的 `--repeat N` 会把这一点补上。
2. 新 run 里 go 仍有 1 次输出被截断（`finish_reason=length`，coder 输出 4.5k tokens 后重试），
   这是推理模型 + 整文件重写的固有问题，未在本阶段处理。
3. 重复写入只降到了 1 次，没有做去重逻辑——收益太小，不值得为它改补丁落盘路径。

## 6. 看到了但没做的优化（附原因）

| 想法 | 为什么没做 |
|---|---|
| 让 coder 优先用 `edits` 而非整文件 `content` | 会显著降低输出量，但也会提高补丁冲突率；M4 的教训是"改输出形态"要先有评测支撑，留给 M7.2 的重复运行来判定 |
| 同一 step 内同路径补丁去重 | 收益是 1 次工具调用，改动落在补丁落盘的核心路径上，风险收益不匹配 |
| 审查阶段按 blocker 文件精确重开任务 | 现在已有 `blockers.file ∩ task.files` 逻辑，但模型给的 `file` 经常是空或不准；等审查器拿到真实 diff 后（本次改动）再观察一轮更稳妥 |
| 缓存/复用 design 阶段的上下文 | 需要跨阶段上下文管理，属于架构级改动，不在"小且安全"范围内 |
