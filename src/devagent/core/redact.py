"""密钥与敏感信息脱敏。

两个使用点：
1. 日志 / 事件的 payload 落盘前；
2. `runs/<id>/prompts/` 保存 LLM 请求前。

规则宁可多脱一点：误脱一行日志，代价远小于把密钥写进磁盘。
"""

from __future__ import annotations

import re
from collections.abc import MutableMapping
from typing import Any

MASK = "***"

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # OpenAI / DeepSeek 风格
    (re.compile(r"sk-[A-Za-z0-9_\-]{12,}"), MASK),
    # Bearer token
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{8,}"), f"Bearer {MASK}"),
    # AWS access key
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), MASK),
    # PEM 私钥整块
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        MASK,
    ),
)

# key=value / key: value 形式（api_key, token, secret, password ...）
# 兼容两种写法：token=xxx 与 JSON 的 'token': 'xxx'
_KV = re.compile(
    r"(?i)\b((?:api[_-]?key|access[_-]?key|secret|token|password|passwd|credential)s?)"
    r"(['\"]?)"
    r"(\s*[=:]\s*)"
    r"(['\"]?)"
    r"([^\s'\",;]{4,})"
    r"\4"
)


def _kv_repl(match: re.Match[str]) -> str:
    quote = match.group(4)
    return f"{match.group(1)}{match.group(2)}{match.group(3)}{quote}{MASK}{quote}"


def redact(text: str) -> str:
    """对单段文本脱敏。幂等：对已脱敏文本再跑一次结果不变。"""
    if not text:
        return text
    out = text
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    out = _KV.sub(_kv_repl, out)
    return out


_SENSITIVE_KEY = re.compile(
    r"(?i)(api[_-]?key|access[_-]?key|secret|token|password|passwd|credential)"
)


def redact_obj(obj: Any) -> Any:
    """递归脱敏 dict / list / str。

    dict 额外按**键名**判断：`{"api_key": "..."}` 这种形式值本身没有特征，
    只能靠键名识别。宁可多遮一个无害字段，也不要漏一个密钥。
    """
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        cleaned: dict[Any, Any] = {}
        for key, value in obj.items():
            if (
                isinstance(key, str)
                and _SENSITIVE_KEY.search(key)
                and isinstance(value, str)
                and value
                and value != MASK
            ):
                cleaned[key] = MASK
            else:
                cleaned[key] = redact_obj(value)
        return cleaned
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v) for v in obj]
    return obj


def redact_processor(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """structlog processor：在渲染前把整个 event_dict 脱敏。"""
    return {key: redact_obj(value) for key, value in event_dict.items()}
