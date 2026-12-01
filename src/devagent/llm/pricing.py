"""模型价目与成本估算。

重要：`config/pricing.yaml` 里的数字是**示例值**，会随厂商调价失效。
- 有配置文件 → 用配置里的值，并在报告里注明"按配置价目估算"；
- 模型不在表里 → 成本记 0，并标记 `known=False`，报告里明确写"成本未统计"。

宁可在报告里承认没算，也不编一个看起来精确的数字。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from devagent.core.types import Usage


@dataclass(frozen=True)
class ModelPrice:
    """单位：美元 / 百万 token。"""

    prompt_per_mtok: float
    completion_per_mtok: float
    cached_per_mtok: float = 0.0


def load_prices(path: Path | None = None) -> dict[str, ModelPrice]:
    if path is None or not path.exists():
        return {}
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return {}
    models = raw.get("models") if isinstance(raw, dict) else None
    if not isinstance(models, dict):
        return {}
    prices: dict[str, ModelPrice] = {}
    for name, spec in models.items():
        if not isinstance(spec, dict):
            continue
        prices[str(name)] = ModelPrice(
            prompt_per_mtok=float(spec.get("prompt_per_mtok", 0.0)),
            completion_per_mtok=float(spec.get("completion_per_mtok", 0.0)),
            cached_per_mtok=float(spec.get("cached_per_mtok", 0.0)),
        )
    return prices


class Pricing:
    def __init__(self, prices: dict[str, ModelPrice] | None = None) -> None:
        self._prices = prices or {}

    def cost(self, model: str, usage: Usage) -> tuple[float, bool]:
        """返回 (成本, 是否已知价目)。未知模型返回 (0.0, False)。"""
        price = self._prices.get(model) or self._prices.get(model.split("/")[-1])
        if price is None:
            return 0.0, False
        uncached = max(usage.prompt_tokens - usage.cached_tokens, 0)
        total = (
            uncached * price.prompt_per_mtok
            + usage.cached_tokens * price.cached_per_mtok
            + usage.completion_tokens * price.completion_per_mtok
        ) / 1_000_000
        return round(total, 6), True

    def known_models(self) -> list[str]:
        return sorted(self._prices)
