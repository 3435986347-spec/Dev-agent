"""价目与成本：峰谷、缓存命中、未知模型。

这些数字会直接影响"这次跑了多少钱"的结论，错了比没有更糟。
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from devagent.core.types import Usage
from devagent.llm.pricing import Pricing, _is_peak, load_prices

PRICING = Path("config/pricing.yaml")


def _usage(prompt: int = 1_000_000, completion: int = 1_000_000, cached: int = 0) -> Usage:
    return Usage(prompt_tokens=prompt, completion_tokens=completion, cached_tokens=cached)


def test_deepseek_flash_is_priced() -> None:
    prices = load_prices(PRICING)
    assert "deepseek-flash" in prices
    price = prices["deepseek-flash"]
    assert price.source.startswith("https://api-docs.deepseek.com")
    assert price.verified_at == "2026-12-01"


def test_peak_is_double_off_peak() -> None:
    pricing = Pricing(load_prices(PRICING))
    peak = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)      # 周二 02:00 UTC
    off = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)      # 周二 12:00 UTC
    peak_cost, _ = pricing.cost("deepseek-flash", _usage(), at=peak)
    off_cost, _ = pricing.cost("deepseek-flash", _usage(), at=off)
    assert peak_cost == 1.5   # 0.3 输入 + 1.2 输出
    assert off_cost == 0.75
    assert abs(peak_cost - 2 * off_cost) < 1e-9


def test_weekend_is_off_peak() -> None:
    assert _is_peak(datetime(2026, 12, 5, 2, 0, tzinfo=UTC)) is False   # 周六
    assert _is_peak(datetime(2026, 12, 1, 2, 0, tzinfo=UTC)) is True    # 周二
    assert _is_peak(datetime(2026, 12, 1, 5, 0, tzinfo=UTC)) is False   # 峰时之间的空档


def test_cache_hit_is_cheaper() -> None:
    pricing = Pricing(load_prices(PRICING))
    at = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)
    uncached, _ = pricing.cost("deepseek-flash", _usage(cached=0), at=at)
    cached, _ = pricing.cost("deepseek-flash", _usage(cached=1_000_000), at=at)
    assert cached < uncached


def test_unknown_model_is_marked_unknown() -> None:
    pricing = Pricing(load_prices(PRICING))
    cost, known = pricing.cost("no-such-model", _usage())
    assert cost == 0.0
    assert known is False


def test_missing_file_yields_no_prices() -> None:
    assert load_prices(Path("config/does-not-exist.yaml")) == {}
