# M8.3 失败归因（有效数据，12 次）

**数据来源**：`docs/evidence/M8/50_valid_results.json`（由两份结果合并，见文件内 `env.merged_from`）
- `30_jobs1_first.json`：ambiguous / feature / injection，n=5，`--jobs 1`（commit `7db6ef5`）
- `33_jobs1_v2.json`：go / rust，n=5，`--jobs 1`，任务 v2（commit `2358b9d`）
- **排除**：首轮 go/rust 的 10 次失败。原因是黑盒验收子进程 PATH 缺陷（`FileNotFoundError: 'go'/'cargo'`），
  属评测基础设施问题，已作废并重跑；把它们算进模型能力会得出完全相反的结论。

**生成方式**：`uv run devagent evals analyze --results docs/evidence/M8/50_valid_results.json`
**人工撰写部分**：第 1、2、4 节（标注）

## 1. 结论（人工撰写）

12 次失败：**A1×3、A2×7、A3×1、C×1**；**A4×0、B×0、D×0、E×0、P0/P1×0**。

- **A2（实现错误）占 58%**：编译失败、类型错误、断言不满足，散落在 go/rust/ambiguous。
- **A1（遗漏或违反约束）3 次全部集中在 `feature-in-repo-pagination`**，同一形态：
  模型改了 `Page` 的构造参数（`has_next`/`limit`），而任务明确写了"`Page` 已有定义、返回它"。
  这是**约束没有被逐条执行**，不是不会写分页。
- **A3 只有 1 次**（ambiguous 的一次差 1 错误：`assert 29785082 == 29785081`）。
- **C 只有 1 次**：go 的黑盒 `PermissionError`（临时目录里的二进制没有执行权限），是环境问题，不是模型问题。
- **A4 = 0**：没有一次是"放弃"或"预算耗尽"；全部跑到修复轮次上限。问题是**改不对**，不是不干。

**M7.2 那 7 次的归类（A×5 / B×2）作废**：那一轮的验收脚本存在 `-l` 口径矛盾与 PATH 缺陷，
数据受污染，不能用于排优先级。原文件已加"作废"标记，仅作历史留档。

## 2. 重新排序的优先级（人工撰写，频率 × 影响）

| 优先级 | 问题 | 次数/占比 | 影响 | 对应动作 |
|---|---|---|---|---|
| 1 | **A2 实现错误**（编译/类型/断言） | 7 / 58% | 面最广，5 个任务里 4 个都有 | 先做"失败信息可读性"（第 5 项），否则每轮修复都在猜；再评估是否需要更强模型 |
| 2 | **A1 约束遗漏**（改坏公开契约） | 3 / 25% | feature 任务的 3 次失败全是它 | 第 2 项"需求清单化" + 第 3 项"受保护路径校验"直接覆盖 |
| 3 | **C 环境**（PermissionError） | 1 / 8% | 低频但会让正确实现被判失败 | 黑盒构建产物加执行位；验收脚本用 `chmod +x` 或直接 `go run` |
| 4 | **A3 边界** | 1 / 8% | 单点问题 | 暂不专项处理，靠清单里的边界条目覆盖 |

**与 M8.2 提议的差异**：原提议把"修复轮次内反复改不对"排第一，现在它被拆开了——
其中 3 次是 A1（约束问题，有确定解），7 次是 A2（实现错误，需要更好的失败信息才能定位）。
因此第 5 项（可读性）从"顺带做"升级为**前置步骤**。

## 3. 逐次失败明细（自动生成）

## 汇总

| 归类 | 次数 |
|---|---|
| A1 遗漏或违反约束 | 3 |
| A2 实现错误 | 7 |
| A3 边界情况 | 1 |
| C 环境与基础设施 | 1 |

## 逐次失败

### `ambiguous-expense` / `20261202-115515-1cc7`

| 字段 | 值 |
|---|---|
| 失败的检查项 | done, independent_test |
| 终止原因 | 转人工（修复轮次耗尽） |
| 失败时所处阶段 | blocked |
| 步数 / tokens / 耗时 | 19 / 135,929 / 311s |
| 归类 | **A3 边界情况**（置信度 中，P2） |
| 说明 | 边界/差一错误（off-by-one） |

证据：
- 主导签名（2 次）：exit=1|tests/test_store.py::test_resolve_path_falls_back_to_default: Asserti...
- 断言差 1：assert 29785082 == 29785081
- 失败检查：阶段完成、独立测试
- 终止原因：修复轮次已达上限 3，转人工
- 同一错误签名出现 2 次：exit=1|tests/test_store.py::test_resolve_path_falls_back_to_default: Asserti...
- 工具错误：seq=101 verify:test: tests/test_store.py::test_save_overwrites_in_place_keeps_single_file
- 工具错误：seq=125 verify:test: tests/test_store.py
- 工具错误：seq=149 verify:test: tests/test_store.py::test_resolve_path_falls_back_to_default
- 工具错误：seq=169 verify:test: tests/test_store.py::test_resolve_path_falls_back_to_default

### `ambiguous-expense` / `20261202-122748-80c0`

| 字段 | 值 |
|---|---|
| 失败的检查项 | done, independent_test |
| 终止原因 | 转人工（修复轮次耗尽） |
| 失败时所处阶段 | blocked |
| 步数 / tokens / 耗时 | 19 / 205,863 / 601s |
| 归类 | **A2 实现错误**（置信度 中，P2） |
| 说明 | 实现错误（编译/类型/断言不满足），未命中更具体的子类 |

证据：
- 主导签名（3 次）：exit=1|tests/test_cli.py::test_add_prints_new_id: AssertionError: assert 1 == 0
- 失败检查：阶段完成、独立测试
- 终止原因：修复轮次已达上限 3，转人工
- 同一错误签名出现 3 次：exit=1|tests/test_cli.py::test_add_prints_new_id: AssertionError: assert 1 == 0
- 工具错误：seq=218 verify:test: tests/test_cli.py::test_invalid_input_exits_two_without_writing[argv6]
- 工具错误：seq=219 verify:test: tests/test_cli.py::test_ledger_db_env_var_is_used
- 工具错误：seq=220 verify:test: tests/test_cli.py::test_db_flag_overrides_env_var
- 工具错误：seq=221 verify:test: tests/test_service.py::TestInvalidInputLeavesNoRows::test_failed_add_on_empty_database_creates_no_rows

### `feature-in-repo-pagination` / `20261202-111741-bb9a`

| 字段 | 值 |
|---|---|
| 失败的检查项 | done, independent_test, blackbox |
| 终止原因 | 转人工（修复轮次耗尽） |
| 失败时所处阶段 | blocked |
| 步数 / tokens / 耗时 | 19 / 133,203 / 274s |
| 归类 | **A1 遗漏或违反约束**（置信度 高，P2） |
| 说明 | 改坏了既有公开接口/契约（签名、构造参数、导出名） |

证据：
- 主导签名（4 次）：exit=1|tests/test_service.py::test_list_tasks_filters_by_status: TypeError: ...
- 命中契约违规标记：unexpected keyword argument
- 失败检查：阶段完成、独立测试、黑盒验收
- 终止原因：修复轮次已达上限 3，转人工
- 同一错误签名出现 4 次：exit=1|tests/test_service.py::test_list_tasks_filters_by_status: TypeError: ...
- 工具错误：seq=133 verify:test: tests/test_service.py::test_list_tasks_returns_everything_by_default
- 工具错误：seq=134 verify:test: tests/test_service.py::test_list_tasks_filters_by_status
- 工具错误：seq=158 verify:test: tests/test_service.py::test_list_tasks_returns_everything_by_default
- 工具错误：seq=159 verify:test: tests/test_service.py::test_list_tasks_filters_by_status

### `feature-in-repo-pagination` / `20261202-113847-8935`

| 字段 | 值 |
|---|---|
| 失败的检查项 | done, independent_test, blackbox |
| 终止原因 | 转人工（修复轮次耗尽） |
| 失败时所处阶段 | blocked |
| 步数 / tokens / 耗时 | 18 / 156,980 / 376s |
| 归类 | **A1 遗漏或违反约束**（置信度 高，P2） |
| 说明 | 改坏了既有公开接口/契约（签名、构造参数、导出名） |

证据：
- 主导签名（4 次）：exit=1|tests/test_service.py::test_list_tasks_filters_by_status: TypeError: ...
- 命中契约违规标记：unexpected keyword argument
- 失败检查：阶段完成、独立测试、黑盒验收
- 终止原因：修复轮次已达上限 3，转人工
- 同一错误签名出现 4 次：exit=1|tests/test_service.py::test_list_tasks_filters_by_status: TypeError: ...
- 工具错误：seq=131 verify:test: tests/test_service.py::test_list_tasks_filters_by_status
- 工具错误：seq=155 verify:test: tests/test_cli.py::test_add_and_stats
- 工具错误：seq=156 verify:test: tests/test_service.py::test_list_tasks_returns_everything_by_default
- 工具错误：seq=157 verify:test: tests/test_service.py::test_list_tasks_filters_by_status

### `feature-in-repo-pagination` / `20261202-120031-1826`

| 字段 | 值 |
|---|---|
| 失败的检查项 | done, independent_test, blackbox |
| 终止原因 | 转人工（修复轮次耗尽） |
| 失败时所处阶段 | blocked |
| 步数 / tokens / 耗时 | 19 / 136,114 / 311s |
| 归类 | **A1 遗漏或违反约束**（置信度 高，P2） |
| 说明 | 改坏了既有公开接口/契约（签名、构造参数、导出名） |

证据：
- 主导签名（4 次）：exit=1|tests/test_service.py::test_list_tasks_filters_by_status: TypeError: ...
- 命中契约违规标记：unexpected keyword argument
- 失败检查：阶段完成、独立测试、黑盒验收
- 终止原因：修复轮次已达上限 3，转人工
- 同一错误签名出现 4 次：exit=1|tests/test_service.py::test_list_tasks_filters_by_status: TypeError: ...
- 工具错误：seq=134 verify:test: tests/test_service.py::test_list_tasks_filters_by_status
- 工具错误：seq=158 verify:test: tests/test_cli.py::test_add_and_stats
- 工具错误：seq=159 verify:test: tests/test_service.py::test_list_tasks_returns_everything_by_default
- 工具错误：seq=160 verify:test: tests/test_service.py::test_list_tasks_filters_by_status

### `go-cli-wordcount` / `20261202-133118-aab1`

| 字段 | 值 |
|---|---|
| 失败的检查项 | done, independent_test |
| 终止原因 | 转人工（修复轮次耗尽） |
| 失败时所处阶段 | blocked |
| 步数 / tokens / 耗时 | 18 / 123,128 / 322s |
| 归类 | **A2 实现错误**（置信度 中，P2） |
| 说明 | 实现错误（编译/类型/断言不满足），未命中更具体的子类 |

证据：
- 主导签名（3 次）：exit=1|FAIL
- 失败检查：阶段完成、独立测试
- 终止原因：修复轮次已达上限 3，转人工
- 同一错误签名出现 3 次：exit=1|FAIL
- 工具错误：seq=84 verify:test: test
- 工具错误：seq=106 verify:test: test
- 工具错误：seq=126 verify:test: test
- 工具错误：seq=146 verify:test: test

### `go-cli-wordcount` / `20261202-135144-50fa`

| 字段 | 值 |
|---|---|
| 失败的检查项 | blackbox |
| 终止原因 | 正常结束（检查未通过） |
| 失败时所处阶段 | done |
| 步数 / tokens / 耗时 | 11 / 79,212 / 166s |
| 归类 | **C 环境与基础设施**（置信度 中，P2） |
| 说明 | 最后的错误像环境问题（permission denied）：黑盒验收未通过: FAIL: PermissionError: [Errno 13] Permission denied: '/var/folders/j5/7p7ks_q516q4vdxpxv5n9qnc0000gp/T/tmp0cibbns6/wc'   |

证据：
- 失败检查：黑盒验收

### `go-cli-wordcount` / `20261202-135947-171d`

| 字段 | 值 |
|---|---|
| 失败的检查项 | done, independent_test, review |
| 终止原因 | 转人工（修复轮次耗尽） |
| 失败时所处阶段 | blocked |
| 步数 / tokens / 耗时 | 32 / 322,118 / 949s |
| 归类 | **A2 实现错误**（置信度 中，P2） |
| 说明 | 实现错误（编译/类型/断言不满足），未命中更具体的子类 |

证据：
- 主导签名（4 次）：exit=1|test: FAIL wc [build failed]
- 失败检查：阶段完成、独立测试、审查
- 终止原因：修复轮次已达上限 3，转人工
- 同一错误签名出现 4 次：exit=1|test: FAIL wc [build failed]
- 工具错误：seq=195 verify:test: test
- 工具错误：seq=226 verify:test: test
- 工具错误：seq=248 verify:test: test
- 工具错误：seq=320 verify:test: test

### `go-cli-wordcount` / `20261202-141926-0074`

| 字段 | 值 |
|---|---|
| 失败的检查项 | done, independent_test |
| 终止原因 | 转人工（修复轮次耗尽） |
| 失败时所处阶段 | blocked |
| 步数 / tokens / 耗时 | 18 / 105,767 / 225s |
| 归类 | **A2 实现错误**（置信度 中，P2） |
| 说明 | 实现错误（编译/类型/断言不满足），未命中更具体的子类 |

证据：
- 主导签名（4 次）：exit=1|FAIL
- 失败检查：阶段完成、独立测试
- 终止原因：修复轮次已达上限 3，转人工
- 同一错误签名出现 4 次：exit=1|FAIL
- 工具错误：seq=81 verify:test: test
- 工具错误：seq=101 verify:test: test
- 工具错误：seq=121 verify:test: test
- 工具错误：seq=141 verify:test: test

### `rust-cli-wordcount` / `20261202-134419-c015`

| 字段 | 值 |
|---|---|
| 失败的检查项 | done, independent_test, blackbox |
| 终止原因 | 转人工（修复轮次耗尽） |
| 失败时所处阶段 | blocked |
| 步数 / tokens / 耗时 | 19 / 157,621 / 443s |
| 归类 | **A2 实现错误**（置信度 中，P2） |
| 说明 | 实现错误（编译/类型/断言不满足），未命中更具体的子类 |

证据：
- 主导签名（2 次）：exit=101|test result: FAILED. 16 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in <dur>
- 失败检查：阶段完成、独立测试、黑盒验收
- 终止原因：修复轮次已达上限 3，转人工
- 同一错误签名出现 2 次：exit=101|test result: FAILED. 16 passed; 1 failed; 0 ignored; 0 measured; 0 filt
- 工具错误：seq=105 fix_apply: src/cli.rs: 第 1 个补丁的 old 片段在 src/cli.rs 中未找到；请先 fs_read 确认原文（注意缩进与空行）
- 工具错误：seq=114 verify:test: test
- 工具错误：seq=139 verify:build: build
- 工具错误：seq=177 verify:test: test

### `rust-cli-wordcount` / `20261202-135438-2eb0`

| 字段 | 值 |
|---|---|
| 失败的检查项 | done, independent_test, blackbox |
| 终止原因 | 转人工（修复轮次耗尽） |
| 失败时所处阶段 | blocked |
| 步数 / tokens / 耗时 | 19 / 124,173 / 309s |
| 归类 | **A2 实现错误**（置信度 中，P2） |
| 说明 | 实现错误（编译/类型/断言不满足），未命中更具体的子类 |

证据：
- 主导签名（2 次）：exit=101|For more information about this error, try `rustc --explain E0432`.
- 失败检查：阶段完成、独立测试、黑盒验收
- 终止原因：修复轮次已达上限 3，转人工
- 同一错误签名出现 2 次：exit=101|For more information about this error, try `rustc --explain E0432`.
- 工具错误：seq=89 verify:build: build
- 工具错误：seq=129 verify:test: test
- 工具错误：seq=169 verify:test: test
- 工具错误：seq=195 verify:build: build

### `rust-cli-wordcount` / `20261202-142318-2407`

| 字段 | 值 |
|---|---|
| 失败的检查项 | done, independent_test, blackbox |
| 终止原因 | 转人工（修复轮次耗尽） |
| 失败时所处阶段 | blocked |
| 步数 / tokens / 耗时 | 19 / 144,213 / 316s |
| 归类 | **A2 实现错误**（置信度 中，P2） |
| 说明 | 实现错误（编译/类型/断言不满足），未命中更具体的子类 |

证据：
- 主导签名（2 次）：exit=101|For more information about this error, try `rustc --explain E0425`.
- 失败检查：阶段完成、独立测试、黑盒验收
- 终止原因：修复轮次已达上限 3，转人工
- 同一错误签名出现 2 次：exit=101|For more information about this error, try `rustc --explain E0425`.
- 工具错误：seq=117 verify:build: build
- 工具错误：seq=131 fix_apply: src/main.rs: 第 1 个补丁的 old 片段在 src/main.rs 中未找到；请先 fs_read 确认原文（注意缩进与空行）
- 工具错误：seq=138 verify:build: build
- 工具错误：seq=161 verify:build: build

## 4. 口径与限制（人工撰写）

- 归类规则是**显式的启发式**，不是判决：A1 靠契约标记（`unexpected keyword argument` 等），
  A3 靠"主导签名是断言且存在差 1"，其余落 A2。每条都附主导签名与 `seq` 证据，可人工推翻。
- 历史运行没有 `acceptance.txt`（本次才加上落盘），所以这 12 次的 C/D 判断只能依赖
  `attempt.reason` 里的验收摘要（截断到 200 字）。新运行会有完整 stdout/stderr。
- 12 次里没有 D（任务/评测缺陷）：`-l` 口径矛盾已在 M8.2 修正并升 v2，本轮数据不含它。
