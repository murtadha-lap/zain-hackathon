"""Token prices for cost estimates. Local (vLLM) models are free; cloud models use the price set on the
model row, or the list price below when it is empty (USD per 1M tokens, Anthropic first-party API)."""
from __future__ import annotations

KNOWN_PRICES: dict[str, tuple[float, float]] = {
    "claude-fable-5-2": (8.0, 40.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.0, 5.0),
}


def is_local(provider: str) -> bool:
    return provider == "vllm"


def prices_for(provider: str, model_id: str, price_in: float | None, price_out: float | None) -> tuple[float, float] | None:
    """(input, output) USD per 1M tokens, or None when the price of a cloud model is unknown."""
    if is_local(provider):
        return (0.0, 0.0)
    if price_in is not None and price_out is not None:
        return (float(price_in), float(price_out))
    return KNOWN_PRICES.get(model_id)


def prices_for_row(row) -> tuple[float, float] | None:
    return prices_for(row.provider, row.model_id, row.price_in_per_mtok, row.price_out_per_mtok)


def cost_usd(prices: tuple[float, float] | None, tokens_in: int | None, tokens_out: int | None) -> float | None:
    if prices is None:
        return None
    return round(((tokens_in or 0) * prices[0] + (tokens_out or 0) * prices[1]) / 1_000_000, 6)
