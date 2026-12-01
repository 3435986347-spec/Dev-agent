"""模型价目与成本估算。

规则：
- 价目**必须来自厂商官方价格页**，并在 `config/pricing.yaml` 里记录来源与核对日期；
- 支持输入（缓存命中/未命中）、输出分别计价；
- 支持峰谷价（如 DeepSeek 的 off-peak 是峰时的一半），按调用发生的时间选档；
- 模型不在表里 → 成本记 0 并标记 `known=False`，报告里明确写"成本未统计"。

宁可在报告里承认没算，也不编一个看起来精确的数字。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from devagent.core.types import Usage


@dataclass(frozen=True)
class ModelPrice:
    """单位：美元 / 百万 token。

    `off_peak_*` 为空表示该模型没有峰谷价。有的话按调用时间选档：
    DeepSeek 的峰时是 UTC 周一至周五 01:00-04:00 与 06:00-10:00（中国法定节假日除外，
    节假日这一条本实现没有判断，属于已知近似）。
    """

    prompt_per_mtok: float
    completion_per_mtok: float
    cached_per_mtok: float = 0.0
    off_peak_prompt_per_mtok: float | None = None
    off_peak_completion_per_mtok: float | None = None
    off_peak_cached_per_mtok: float | None = None
    source: str = ""
    verified_at: str = ""

    def rates(self, at: datetime | None) -> tuple[float, float, float]:
        """返回 (未命中输入, 输出, 命中输入) 的单价。"""
        if self.off_peak_prompt_per_mtok is None or at is None:
            return self.prompt_per_mtok, self.completion_per_mtok, self.cached_per_mtok
        if _is_peak(at):
            return self.prompt_per_mtok, self.completion_per_mtok, self.cached_per_mtok
        return (
            self.off_peak_prompt_per_mtok,
            self.off_peak_completion_per_mtok or self.completion_per_mtok,
            self.off_peak_cached_per_mtok or self.cached_per_mtok,
        )


def _is_peak(at: datetime) -> bool:
    """DeepSeek 峰时：UTC 周一至周五 01:00-04:00 与 06:00-10:00。"""
    moment = at.astimezone(UTC)
    if moment.weekday() >= 5:
        return False
    hour = moment.hour
    return 1 <= hour < 4 or 6 <= hour < 10


def _opt(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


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
            off_peak_prompt_per_mtok=_opt(spec.get("off_peak_prompt_per_mtok")),
            off_peak_completion_per_mtok=_opt(spec.get("off_peak_completion_per_mtok")),
            off_peak_cached_per_mtok=_opt(spec.get("off_peak_cached_per_mtok")),
            source=str(spec.get("source", "")),
            verified_at=str(spec.get("verified_at", "")),
        )
    return prices


class Pricing:
    def __init__(self, prices: dict[str, ModelPrice] | None = None) -> None:
        self._prices = prices or {}

    def cost(
        self, model: str, usage: Usage, *, at: datetime | None = None
    ) -> tuple[float, bool]:
        """返回 (成本, 是否已知价目)。未知模型返回 (0.0, False)。"""
        price = self._prices.get(model) or self._prices.get(model.split("/")[-1])
        if price is None:
            return 0.0, False
        prompt_rate, completion_rate, cached_rate = price.rates(at or datetime.now(UTC))
        uncached = max(usage.prompt_tokens - usage.cached_tokens, 0)
        total = (
            uncached * prompt_rate
            + usage.cached_tokens * cached_rate
            + usage.completion_tokens * completion_rate
        ) / 1_000_000
        return round(total, 6), True

    def source_of(self, model: str) -> tuple[str, str]:
        """返回 (来源 URL, 核对日期)，供报告标注。"""
        price = self._prices.get(model) or self._prices.get(model.split("/")[-1])
        if price is None:
            return "", ""
        return price.source, price.verified_at

    def known_models(self) -> list[str]:
        return sorted(self._prices)
