# taskhub

一个小型任务管理库。提供内存存储、过滤、服务层与 CLI。

## 安装

```sh
uv sync --all-extras
```

## 运行

```sh
uv run taskhub list
uv run taskhub add "写周报"
```

## 测试

```sh
uv run --no-sync pytest -q
```

## 结构

| 模块 | 职责 |
|---|---|
| `taskhub.models` | 数据模型 `Task`、`Page` |
| `taskhub.store` | 内存存储 `InMemoryStore` |
| `taskhub.filters` | 纯函数过滤 `filter_tasks` |
| `taskhub.service` | 服务层 `TaskService` |
| `taskhub.cli` | 命令行入口 |
