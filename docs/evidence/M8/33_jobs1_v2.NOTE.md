# 关于 `33_jobs1_v2.json` 的 version 字段

- 原始文件：`evals/results/20261202-053118.json`（保留原样，不修改运行产物）
- 问题：聚合函数 `_aggregate()` 没有把 `spec.version` 传进 `TaskOutcome`，导致这一轮的
  `version` 全部显示为 1。
- 事实：任务文件 `evals/tasks/{go,rust}-cli-wordcount.yaml` 在该 commit（`2358b9d`）已是
  `version: 2`，验收脚本也是 v2（`-l/-w/-c` 允许附带文件名）。
- 处理：`_aggregate(version=)` 已修；`docs/evidence/M8/33_jobs1_v2.json` 这份**证据副本**
  已把 version 订正为 2，并在 `env.version_note` 里注明。
- 结论：这一轮的结果按 v2 解读，但仍**不能**与 M7.2 的 v1 结果直接比较。
