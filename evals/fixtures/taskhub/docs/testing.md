# 测试

```sh
uv run --no-sync pytest -q
```

约定：

- 每个模块一个测试文件，文件名与被测模块对应；
- 断言要能说明失败原因，不要只写 `assert result`；
- 不 mock 自己的模块，只 mock 外部 IO。
