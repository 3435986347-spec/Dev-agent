# 架构

```
cli -> service -> filters -> models
                -> store
```

- `cli` 只做参数解析与输出，不放业务逻辑；
- `service` 是唯一对外的用例入口；
- `filters` 是纯函数，输入输出都是数据；
- `store` 只管存取，不做过滤。
