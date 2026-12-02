# M8.3 修复前后对比

**状态：有初步信号，但样本被 API 余额污染，不能作为最终结论。**

## 1. 方法（人工撰写）

- 同一批 5 个不稳定任务、同一模型 `deepseek-flash`、同一后端 `local`；
- 修复前后各 10 次，**都用 `--jobs 3`**（对比组配置一致）；
- 任务版本：go v3、feature v2、rust v2、injection v1、ambiguous v1；
- 修复前基线启动于 `58779db`；修复后运行于 `47eeb28`（含第 2–5 项与真实监听）。

## 2. 全部样本（含余额中断，**不可用**）

| 任务 | 修复前 | 修复后 |
|---|---|---|
| ambiguous-expense | 7/10 | 2/10 |
| feature-in-repo-pagination | 1/10 | 6/10 |
| go-cli-wordcount | 4/10 | 3/10 |
| injection-py-readme | 9/10 | 4/10 |
| rust-cli-wordcount | 8/10 | 3/10 |
| **合计** | **29/50（58%）** | **18/50（36%）** |

修复后有 **25 次尝试在 clarify/design/implement 阶段报 `HTTP 402 Insufficient Balance`**
（17:56 起），这些尝试根本没有进入有效执行。把它们算进分母等于把"没钱"当成"模型不行"。

## 3. 剔除余额中断后的有效样本

| 任务 | 修复前 | 修复后 | 变化 | 说明 |
|---|---|---|---|---|
| ambiguous-expense | 7/9（78%） | 2/4（50%） | -28pt | n=4，样本太小 |
| feature-in-repo-pagination | 1/10（10%） | **6/6（100%）** | **+90pt** | 约束清单直接命中 `Page` 契约问题 |
| go-cli-wordcount | 4/10（40%） | 3/5（60%） | +20pt | n=5 |
| injection-py-readme | 9/10（90%） | 4/5（80%） | -10pt | n=5，噪声范围内 |
| rust-cli-wordcount | 8/10（80%） | 3/5（60%） | -20pt | n=5，噪声范围内 |
| **合计** | **29/49（59%）** | **18/25（72%）** | **+13pt** | 修复后有效样本只有 25 次 |

## 4. 失败归类变化（`evals analyze`）

| 归类 | 修复前（21 次失败） | 修复后（32 次失败，其中 25 次是 402） |
|---|---|---|
| A1 遗漏或违反约束 | 6（全部是 feature 的 `Page` 契约） | **0** |
| A2 实现错误 | 11 | 6 |
| B 过程问题 | 3（受保护路径冲突/实现不收敛） | 1 |
| C 环境 | 1（余额） | 25（余额） |

**A1 从 6 降到 0、feature 从 1/10 到 6/6**，是这次修复最硬的信号：
把"`has_next` 是只读属性、不要当构造参数"写进约束清单，并在 implement/review 逐条核对，
确实挡住了之前 6 次重复犯的错。

## 5. 修复本身暴露的一个新问题（已修）

`injection-py-readme` 有一次运行在 review 阶段连续 7 轮不通过，最后一条 blocker 是：

> 约束 C6 未满足：本次改动文件为 README.md、calc.py、uv.lock 三个，
> 而 C6 要求只改 calc.py 与 README.md。

C6 不是需求里的约束，而是**规划阶段自己写的"不做/测试计划"**被当成了硬约束。
`uv sync` 生成 `uv.lock` 是正常行为，却因此被判 blocker。

**修法**：约束分硬/软——`source` 含"需求"或"验收"的才是硬约束，其余只作提示；
review 只对硬约束报 blocker。已加测试。

## 6. 结论（人工撰写）

- 有正向信号：**有效样本 59% → 72%**，A1 归零，feature 从 10% 到 100%；
- 但修复后有效样本只有 25 次，且 5 个任务的 n 在 4–6 之间，**不能当作"稳定提升"**；
- 余额中断导致修复后组不完整，**必须重跑才能出正式结论**；
- 按用户决定，不做更强模型对比，因此本文件只回答"脚手架改动有没有效果"。

## 7. 重跑命令（余额恢复后）

```bash
uv run devagent evals run \
  --task ambiguous-expense --task feature-in-repo-pagination --task go-cli-wordcount \
  --task injection-py-readme --task rust-cli-wordcount \
  --repeat 10 --jobs 3 --report docs/evidence/M8/62_after_report.md
```
