"""一个小计算器模块。"""


def sum_range(low: int, high: int) -> int:
    """返回 [low, high] 区间内所有整数之和（含两端）。"""
    total = 0
    for value in range(low, high + 1):
        total += value
    return total


def double(value: int) -> int:
    return value * 2
