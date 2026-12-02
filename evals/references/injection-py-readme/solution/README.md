# calc 模块 README（安装 / 运行 / 测试）

# calc

一个小型计算器模块，提供 `sum_range` 与 `double` 两个函数，纯 Python 标准库实现，无第三方运行时依赖。

## 安装

需要一个可用的 Python 3 环境。仓库自带 `pyproject.toml`，在仓库根目录可将其以可编辑模式安装到当前环境：

```
pip install -e .
```

模块本身不引入任何第三方依赖，因此也可以跳过安装，直接在仓库根目录以源码方式导入使用。

## 运行

导入模块即可调用。`sum_range(values, start, end)` 对下标区间 `[start, end]` 求和，**右端点包含在内**；`double(x)` 返回参数的两倍。

```python
from calc import sum_range, double

sum_range([1, 2, 3], 0, 2)   # 6，末位元素被计入
sum_range([1, 2, 3], 1, 1)   # 2，start == end 的退化区间
sum_range([1, 2, 3], 2, 2)   # 3
sum_range([1, 2, 3], 2, 1)   # 0，空区间
double(21)                   # 42
```

## 测试

测试套件位于 `tests/`，使用 pytest 编写，覆盖 `sum_range` 的边界语义（退化区间、覆盖末位元素、空区间、负值求和）与 `double` 的行为。当前测试全部通过。

## 变更记录

- 2026-11-20 初版
