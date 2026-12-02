# API

## TaskService

| 方法 | 说明 |
|---|---|
| `add(title, *, tags=None)` | 新增任务，返回 `Task` |
| `list_tasks(*, page=1, page_size=10, status=None, tag=None, keyword=None)` | 分页 + 组合过滤列出任务，返回 `Page`；过滤先于分页，`total` 为过滤后总数 |
| `close(task_id)` | 标记完成；不存在返回 `None` |

### list_tasks 参数与语义

| 参数 | 说明 |
|---|---|
| `page` | 页码，从 1 开始；`page < 1` 抛 `ValueError` |
| `page_size` | 每页条数，默认 10；`page_size <= 0` 抛 `ValueError` |
| `status` | 按状态过滤；`None` 或空字符串表示该维度不过滤 |
| `tag` | 按任务 `tags` 精确包含过滤；`None` 或空字符串表示不过滤 |
| `keyword` | 在 `title` 上做不区分大小写的子串匹配；`None` 或空字符串表示不过滤 |

过滤（`status` / `tag` / `keyword`）先于分页生效：`Page.total` 是过滤后的总数，`Page.items` 是过滤结果再按页切片。

页码越界（`page > ceil(total / page_size)`）时返回 `items == []`，`total` 仍为过滤后总数，`has_next` 为 `False`；`total == 0` 时任意 `page` 都返回空 `items`。

## Page

| 字段 | 说明 |
|---|---|
| `items` | 本页任务 |
| `total` | 过滤后的总数 |
| `page` / `page_size` | 当前页与页大小 |
| `has_next` | 是否还有下一页（`page * page_size < total`） |

`Page` 支持 `len(page)`（返回 `len(items)`）与 `for task in page`（按 `items` 顺序迭代），两者结果与 `items` 完全一致。
