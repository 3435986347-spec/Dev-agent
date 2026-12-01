"""JSON Schema 净化：把 Pydantic 产出的 schema 变成模型容易遵守的形状。

两个必须处理的问题：
1. `$ref` / `$defs`：部分模型（尤其小模型与自建推理服务）对引用支持很差，
   表现为"字段全丢"或"编造字段名"，所以内联展开；
2. `title`：Pydantic 给每个字段都加 title，白占 token 且干扰模型。
"""

from __future__ import annotations

from typing import Any

_MAX_DEPTH = 40


def _resolve(
    node: Any, defs: dict[str, Any], seen: frozenset[str], depth: int
) -> Any:
    # 深度保护只作用于**结构节点**（dict/list）。曾经的写法把标量也一并替换成
    # {"type": "object"}，导致 `minLength: 1` 变成 `minLength: {"type":"object"}`，
    # 整个 function schema 被服务端判为非法（HTTP 400）。
    if isinstance(node, dict):
        if depth > _MAX_DEPTH:
            return {"type": "object"}
        ref = node.get("$ref")
        if isinstance(ref, str):
            name = ref.rsplit("/", 1)[-1]
            if name in seen:
                # 递归结构（如树节点）无法内联，退化成宽松对象
                return {"type": "object"}
            target = defs.get(name, {})
            resolved = _resolve(target, defs, seen | {name}, depth + 1)
            extra = {k: v for k, v in node.items() if k != "$ref"}
            if extra and isinstance(resolved, dict):
                merged = dict(resolved)
                merged.update(_resolve(extra, defs, seen, depth + 1))
                return merged
            return resolved
        return {
            key: _resolve(value, defs, seen, depth + 1)
            for key, value in node.items()
            if key != "$defs"
        }
    if isinstance(node, list):
        if depth > _MAX_DEPTH:
            return []
        return [_resolve(item, defs, seen, depth + 1) for item in node]
    return node


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    defs = schema.get("$defs") or {}
    result = _resolve(schema, defs if isinstance(defs, dict) else {}, frozenset(), 0)
    if isinstance(result, dict):
        result.pop("$defs", None)
    return result if isinstance(result, dict) else {}


def strip_titles(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: strip_titles(v) for k, v in node.items() if k != "title"}
    if isinstance(node, list):
        return [strip_titles(item) for item in node]
    return node


def compact_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """内联引用 + 去 title，得到可直接塞进 function.parameters 的 schema。"""
    compacted = strip_titles(inline_refs(schema))
    return compacted if isinstance(compacted, dict) else {}
