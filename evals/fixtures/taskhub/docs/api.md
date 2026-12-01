# API

## TaskService

| 方法 | 说明 |
|---|---|
| `add(title, *, tags=None)` | 新增任务，返回 `Task` |
| `list_tasks(*, status=None, tag=None, keyword=None)` | 列出任务（当前无分页） |
| `close(task_id)` | 标记完成；不存在返回 `None` |

## Page

| 字段 | 说明 |
|---|---|
| `items` | 本页任务 |
| `total` | 过滤后的总数 |
| `page` / `page_size` | 当前页与页大小 |
| `has_next` | 是否还有下一页 |
