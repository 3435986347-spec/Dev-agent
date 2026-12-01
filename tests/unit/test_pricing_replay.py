from __future__ import annotations

import json
from pathlib import Path

import pytest

from devagent.core.types import Usage
from devagent.errors import ProviderError
from devagent.llm.base import LLMRequest, Message
from devagent.llm.pricing import ModelPrice, Pricing, load_prices
from devagent.llm.replay import ReplayProvider
from devagent.logging_setup import configure_logging


def test_load_prices_from_yaml(tmp_path: Path) -> None:
    path = tmp_path / "pricing.yaml"
    path.write_text(
        "models:\n  m1:\n    prompt_per_mtok: 1.0\n    completion_per_mtok: 2.0\n",
        encoding="utf-8",
    )
    prices = load_prices(path)
    assert prices["m1"].prompt_per_mtok == 1.0


def test_load_prices_missing_file(tmp_path: Path) -> None:
    assert load_prices(tmp_path / "nope.yaml") == {}


def test_load_prices_broken_yaml(tmp_path: Path) -> None:
    path = tmp_path / "pricing.yaml"
    path.write_text("models: [unclosed\n", encoding="utf-8")
    assert load_prices(path) == {}


def test_cost_uses_cached_price() -> None:
    pricing = Pricing(
        {"m": ModelPrice(prompt_per_mtok=1.0, completion_per_mtok=0.0, cached_per_mtok=0.1)}
    )
    usage = Usage(prompt_tokens=1000, cached_tokens=500, completion_tokens=0)
    cost, known = pricing.cost("m", usage)
    assert known
    assert cost == pytest.approx(500 * 1.0 / 1e6 + 500 * 0.1 / 1e6)


def test_unknown_model_is_unpriced() -> None:
    cost, known = Pricing({}).cost("nope", Usage(prompt_tokens=1000))
    assert cost == 0.0
    assert not known


def test_known_models_sorted() -> None:
    pricing = Pricing({"b": ModelPrice(0, 0), "a": ModelPrice(0, 0)})
    assert pricing.known_models() == ["a", "b"]


def _record(dir_path: Path, index: int, text: str) -> None:
    dir_path.mkdir(parents=True, exist_ok=True)
    payload = {
        "request": {"messages": [{"role": "user", "content": "x"}]},
        "response": {
            "text": text,
            "tool_calls": [{"id": "c1", "name": "emit_result", "arguments": {"a": 1}}],
            "finish_reason": "tool_calls",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost_usd": 0.001},
            "model": "recorded",
        },
    }
    (dir_path / f"{index:03d}-x.json").write_text(json.dumps(payload), encoding="utf-8")


async def test_replay_returns_recorded_responses_in_order(tmp_path: Path) -> None:
    _record(tmp_path, 1, "first")
    _record(tmp_path, 2, "second")
    provider = ReplayProvider(tmp_path)
    assert provider.remaining == 2

    first = await provider.complete(LLMRequest(messages=[Message.user("x")]))
    second = await provider.complete(LLMRequest(messages=[Message.user("x")]))
    assert first.text == "first"
    assert second.text == "second"
    assert first.tool_calls[0].arguments == {"a": 1}
    assert first.usage.cost_usd == 0.001
    assert provider.remaining == 0


async def test_replay_exhausted_raises(tmp_path: Path) -> None:
    provider = ReplayProvider(tmp_path)
    with pytest.raises(ProviderError, match="耗尽"):
        await provider.complete(LLMRequest(messages=[Message.user("x")]))


async def test_replay_corrupted_file_raises(tmp_path: Path) -> None:
    (tmp_path / "001-x.json").write_text("{ broken", encoding="utf-8")
    provider = ReplayProvider(tmp_path)
    with pytest.raises(ProviderError, match="损坏"):
        await provider.complete(LLMRequest(messages=[Message.user("x")]))


def test_configure_logging_is_idempotent() -> None:
    configure_logging("DEBUG", json_logs=False)
    configure_logging("WARNING", json_logs=True)
