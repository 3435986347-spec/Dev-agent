# 外部基准接入设计（SWE-bench 系列）

> 本文只写**接入设计**，不实现。所有外部事实都标注了来源；查不到的直接写"未核实"。
> 最后核对：2026-12-01，commit `a561bc6`。

## 1. 为什么考虑外部基准

自建任务（`evals/tasks/`）能证明"管道通"，但证明不了"与业界可比"：

- 任务是自己写的，难度与分布由我们决定，天然偏向我们擅长的形态；
- 判定标准也是自己定的（DoD + 黑盒验收），没有外部对照；
- 结论无法与任何公开数字比较。

SWE-bench 是目前最通用的"真实仓库 + 真实 issue + 真实测试"基准，适合作为外部对照。

## 2. 数据集版本（来源：SWE-bench 官方仓库 README，2026-12-01）

| 变体 | 规模 | 说明 |
|---|---|---|
| SWE-bench（full） | 完整测试集 | 别名 `full` |
| SWE-bench Lite | 轻量版 | 别名 `lite`（README 的 Downloads 表列出） |
| SWE-bench Verified | **500** 条 | 经人工确认可解的子集，与 OpenAI Preparedness 合作；别名 `verified` |
| SWE-bench Multimodal | v2 为 **480** 条（2026-09-01 开源） | 别名 `multimodal`，含图像 |
| SWE-bench Multilingual | — | CLI 支持别名 `multilingual`；**具体数据集 id 与行数未核实**（README 的 Downloads 表未列出） |

CLI 的 `DATASET` 参数接受别名（`full` / `verified` / `multimodal` / `multilingual`）、
HuggingFace id 或本地路径。

## 3. 数据格式（来源：HuggingFace `SWE-bench/SWE-bench_Verified` 数据集页，500 行 / 1 个 `test` 切分）

17 个字段，原文列名如下：

| 字段 | 类型 | 用途 |
|---|---|---|
| `instance_id` | string | 形如 `astropy__astropy-12907` |
| `repo` | string | 如 `astropy/astropy`（Verified 里共 12 个仓库） |
| `base_commit` | string(40) | 检出点 |
| `environment_setup_commit` | string | 环境准备用的提交（Verified 里 80 个取值） |
| `version` | string | 版本号（Verified 里 53 个取值） |
| `problem_statement` | string | issue 正文，作为任务输入 |
| `hints_text` | string | 提示（可为空） |
| `patch` | string | 官方修复 diff（**评测时不可见**） |
| `test_patch` | string | 测试 diff（评测时由 harness 应用） |
| `FAIL_TO_PASS` | list | 修复后必须通过的用例 |
| `PASS_TO_PASS` | list | 修复前后都必须通过的用例 |
| `eval_script` | string | 评测脚本（bash） |
| `image` | string | 预构建 Docker 镜像名 |
| `log_parser` | string | 日志解析器（12 种） |
| `eval_type` | string | Verified 里只有 `pass_and_fail` |
| `difficulty` | string | 难度分档（4 档） |
| `created_at` | string | 创建日期 |

## 4. 官方评测方式（来源：同上 README）

```bash
# 用 gold patch 自测（验证 harness 可用）
swebench eval verified --gold -i sympy__sympy-20590 --run-id validate-gold

# 评测自己生成的补丁
swebench eval verified -p <predictions.jsonl> --run-id <run_id> -j <workers>
```

- **完全基于 Docker**：每个实例一个镜像，容器内检出 `base_commit`、应用 `test_patch`、
  跑 `FAIL_TO_PASS` / `PASS_TO_PASS`。
- 资源建议（README 原文量级）：x86_64、≥120GB 磁盘、16GB 内存、8 核；
  `--max_workers` 建议 `< min(0.75 * cpu_count, 24)`。
- **arm64 支持是实验性的**（本机正是 arm64）。
- 结果按 `run_id + instance_id` 缓存：换补丁必须换 `run_id`，否则不会重评。

## 5. 与本项目的差距（这是本文最重要的部分）

| 能力 | SWE-bench 需要 | 本机现状 | 差距 |
|---|---|---|---|
| 容器运行时 | 必须 | **不可用**（不能安装） | 阻断 |
| 内核级隔离 | 必须 | `local` 无隔离；`seatbelt` 被系统拒绝 | 阻断 |
| 磁盘 | ≥120GB | 未测（本文不估） | 未核实 |
| 架构 | x86_64 推荐，arm64 实验性 | arm64 | 风险 |
| 网络 | 构建镜像时需要 | 可用 | 满足 |
| 补丁格式 | unified diff | `fs_apply_diff` 已支持 | 满足 |

结论：**本机无法运行 SWE-bench**。这与"没有 Docker"是同一个根因，不是新问题。

## 6. 抽样方案（在能跑之后）

1. **先跑 gold patch 自测**（`--gold`）验证 harness 本身可用——这一步不做，
   后面所有数字都不可信。
2. 从 Verified 抽 **50 条**，按 `repo` 分层（12 个仓库尽量都覆盖），固定随机种子，
   把 `instance_id` 列表写进 `evals/external/swebench-verified-50.txt`。
3. 用 `mini-SWE-agent`（官方配套）或我们自己的 agent 生成 `predictions.jsonl`：
   `{"instance_id": ..., "model_patch": "<unified diff>"}`。
4. 跑 `swebench eval verified -p preds.jsonl --run-id devagent-m7 -j 4`。
5. 报告只写 **resolved 率**与**失败分布**（按 repo / 按 FAIL_TO_PASS 数量），
   不写"接近 SOTA"这类无法验证的话。

## 7. 需要补的沙箱能力

| 能力 | 说明 | 归属 |
|---|---|---|
| 容器执行 | 每个实例一个镜像，只读 rootfs，默认断网 | `RemoteSandbox` / `DockerSandbox` |
| 补丁应用 | 在容器内 `git apply`，失败要能给出原因 | 工具层已有 `fs_apply_diff`，需支持容器 |
| 长时任务 | 单实例可能跑 10+ 分钟 | 需要可中断、可续跑（事件溯源已有基础） |
| 结果回传 | 容器内的测试日志要拉回本地留证 | `RemoteSandbox.stop()` 的同步逻辑 |

## 8. 本阶段结论

- 设计已写清，**实现为零**；
- 阻断原因：本机没有容器运行时，`seatbelt` 又被系统拒绝；
- 解除条件：拿到一台 x86_64 Linux（或可用容器运行时的 macOS），
  先跑通 `swebench eval verified --gold -i <one instance>`，再谈抽样与对比。

## 9. 未核实项（不猜）

- SWE-bench Multilingual 的数据集 id、行数、语言分布；
- arm64 上跑官方镜像的实际成功率（README 只说"实验性"）；
- 本机磁盘是否满足 120GB 要求（未测）。
