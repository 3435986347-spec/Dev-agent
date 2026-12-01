"""回放 Provider：从 `runs/<id>/prompts/` 读取历史请求-响应对，离线复现。

用途：
- 复现一次失败的运行，不烧 token；
- 评测的确定性回归（模型换版本后对比同一批请求的输出）。

限制：严格按文件名顺序回放，请求内容不参与匹配。如果代码改动导致调用顺序
变化，回放会错位——这是刻意的，错位本身就是"流程被改动了"的信号。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from devagent.core.types import Usage
from devagent.errors import ProviderError
from devagent.llm.base import LLMRequest, LLMResponse, ToolCall


class ReplayProvider:
    name = "replay"

    def __init__(self, record_dir: Path, *, model: str = "replay") -> None:
        self._files = sorted(record_dir.glob("*.json")) if record_dir.exists() else []
        self._index = 0
        self.model = model

    @property
    def remaining(self) -> int:
        return max(0, len(self._files) - self._index)

    async def complete(self, req: LLMRequest) -> LLMResponse:
        if self._index >= len(self._files):
            raise ProviderError(
                f"回放素材已耗尽（共 {len(self._files)} 条），但仍有第 "
                f"{self._index + 1} 次调用"
            )
        path = self._files[self._index]
        self._index += 1
        try:
            data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise ProviderError(f"回放素材损坏: {path.name}: {exc}") from exc

        payload = data.get("response") or {}
        usage_raw = payload.get("usage") or {}
        return LLMResponse(
            text=str(payload.get("text") or ""),
            tool_calls=[
                ToolCall(
                    id=str(c.get("id") or "call_0"),
                    name=str(c.get("name") or ""),
                    arguments=dict(c.get("arguments") or {}),
                )
                for c in payload.get("tool_calls") or []
            ],
            finish_reason=str(payload.get("finish_reason") or "stop"),
            usage=Usage(
                prompt_tokens=int(usage_raw.get("prompt_tokens") or 0),
                completion_tokens=int(usage_raw.get("completion_tokens") or 0),
                cached_tokens=int(usage_raw.get("cached_tokens") or 0),
                cost_usd=float(usage_raw.get("cost_usd") or 0.0),
                calls=1,
            ),
            model=str(payload.get("model") or self.model),
        )

    def estimate_tokens(self, text: str) -> int:
        return max(1, int(len(text) / 3))
