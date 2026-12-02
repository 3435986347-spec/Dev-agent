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

## 任务列表：分页与过滤

`TaskService.list_tasks` 支持分页与 status/tag/keyword 组合过滤，返回 `Page`：

```python
page = service.list_tasks(page=1, page_size=10, status=None, tag=None, keyword=None)
```

- `page` 从 1 开始；`page_size` 必须为正整数。`page < 1` 或 `page_size <= 0` 抛 `ValueError`
- 过滤（`status` / `tag` / `keyword`）**先于分页**生效：`page.total` 是过滤后的总数（不是全库总数），`page.items` 是过滤结果再按页切片
- 页码越界（`page > ceil(total / page_size)`）时返回空 `items`，`page.total` 仍为过滤后总数，`has_next` 为 `False`
- `page.has_next` 恒为 `page * page_size < total`，与 `items` 实际长度解耦
- `Page` 支持 `len(page)` 与 `for task in page`，迭代顺序与 `page.items` 完全一致

```python
page = service.list_tasks(page=2, page_size=5, status="done")
len(page)          # 当前页任务数
for task in page:  # 顺序与 page.items 一致
    print(task.title)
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
