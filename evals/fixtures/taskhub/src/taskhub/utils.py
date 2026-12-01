"""小工具函数。"""

from __future__ import annotations


def normalize_title(title: str) -> str:
    """去掉首尾空白，并把连续空白压成一个空格。"""
    return " ".join(title.split())


def parse_tags(raw: str) -> list[str]:
    """把 "a,b, c" 解析成 ["a", "b", "c"]，忽略空项。"""
    return [item.strip() for item in raw.split(",") if item.strip()]
