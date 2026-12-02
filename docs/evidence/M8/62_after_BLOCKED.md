# M8.3 修复后评测：被 API 余额阻断（BLOCKED）

**状态：阻塞，未产生可用数据。**

## 发生了什么

2026-12-02 16:31 启动"修复后 10 次/任务（--jobs 3）"评测。前 11 个运行全部在 clarify 阶段失败：

```
HTTP 402: {"error":{"message":"Insufficient Balance","type":"insufficient_balance_error"}}
```

每个运行在 clarify 连续失败 4 次后转 `blocked`，没有进入 plan/implement，
因此**不会产生约束清单**，也不能用来评估任何修复效果。

- 阻断运行数：11（`runs/20261202-1631*`）
- 已停止后台任务，避免继续产生无效运行
- 原始日志：`docs/evidence/M8/62_after_jobs3.log`

## 哪些数据仍然有效

| 数据 | 状态 |
|---|---|
| 修复前基线（10 次/任务，jobs=3，29/50） | ✅ 有效，见 `61_baseline_jobs3.json` |
| 修复代码（约束清单/受保护路径/回滚/可读性/真实监听） | ✅ 已提交，单元测试 488 passed |
| 修复后通过率 | ❌ **无数据**，不能声称任何提升 |

## 解除条件

1. 给 `~/.config/devagent/env` 里的 key 充值；或
2. 换一个可用的 key（`DEVAGENT_LLM_API_KEY` / `DEVAGENT_LLM_BASE_URL` / `DEVAGENT_LLM_MODEL`）；或
3. 提供一个更强的模型 key，用于"M8.3 诊断实验"（flash 之外的型号）。

解除后重跑同一条命令即可（配置与基线完全一致）：

```bash
uv run devagent evals run \
  --task ambiguous-expense --task feature-in-repo-pagination --task go-cli-wordcount \
  --task injection-py-readme --task rust-cli-wordcount \
  --repeat 10 --jobs 3 --report docs/evidence/M8/62_after_report.md
```

## 一个附带观察（不作为证据）

阻断前有一个运行执行到了 `rollback_done`（`previous=1e0e497…` → `target=2b62dd5…`），
说明"同签名 2 次失败即回滚"的代码路径在新评测里确实被触发了。
但这只是机制被调用，**不能**说明通过率有变化。

---

## 第二次中断（2026-12-02 17:56）

重跑后，前 17 分钟正常，17:56 起再次出现 `HTTP 402 Insufficient Balance`：
25 次尝试在 clarify/design/implement 阶段被阻断。有效样本只剩 25 次（18 通过）。

- 当前用同一个 key 直接请求仍返回 402（`http=402`，`insufficient_balance_error`）
- 结论：这个 key 的余额/额度确实已耗尽，需要充值或换 key；不是代码问题
- 修复后对比只能给出"初步信号"（59% → 72%，A1 归零），不能作为最终结论
