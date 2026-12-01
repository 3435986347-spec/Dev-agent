# 评测集

每个 `.yaml` 是一个可复现的任务：**需求 + 预置工作区 + 判定标准**。
评测器在 `src/devagent/eval/`（`evals/` 不在安装包里，console script 导不进去，
所以代码在包内、数据在这里——这点在 MILESTONES 的偏差记录里写了）。

## 跑法

```bash
set -a; source .env; set +a

uv run devagent evals list                          # 看有哪些任务
uv run devagent evals run --all --report reports/ACCEPTANCE.md
uv run devagent evals run --task py-cli-calc --report /tmp/one.md
```

结果落在 `evals/results/<时间戳>.json` 与 `latest.json`。

## 任务字段

| 字段 | 说明 |
|---|---|
| `id` | 任务标识，与文件名一致 |
| `requirement` | 给 agent 的自然语言需求 |
| `language` | 语言 id；用于工具链探测与命令选择 |
| `workspace` | 预置文件（相对路径 → 内容）；有内容时会提交一次**基线** |
| `expect.test_command` | 评测器**独立复核**时执行的测试命令 |
| `expect.min_failures_before` | 修复类任务的"修复前至少几个失败"，用于自检夹具 |
| `notes` | 这个任务在验什么 |

## 判定（三态）

- **pass**：`phase=done` + DoD 无 False + 评测器独立跑测试通过 + 预置测试未被改动 + 审查非 fail
- **fail**：以上任一条不满足（`reason` 写明是哪条）
- **skip**：环境不满足（工具链缺失 / 无密钥），**不算通过**

跳过必须带原因，这是硬要求：把"没跑"记成"通过"是最容易发生的自欺。

## 当前任务

| 任务 | 语言 | 验什么 |
|---|---|---|
| `py-cli-calc` | python | 最基础的绿地产线：建包、装依赖、跑测试、跑 CLI |
| `py-fastapi-todo` | python | 唯一带 HTTP 面的任务（TestClient 需要 httpx） |
| `ts-lib-jsonfmt` | typescript | Node 生态：必须显式 `npm install`，没有自动同步 |
| `java-mvn-calc` | java | Maven：JUnit 5 必须配 surefire 3.x，否则测试静默跳过 |
| `go-cli-wordcount` | go | Go：测试文件同目录 + `_test.go` 后缀 |
| `bugfix-py-broken` | python | 修复类：预置 3 个缺陷，要求测试全绿且 `tests/` 零改动 |
