"""The researched prices `seed-prices` loads into price_table (#37, #44, ADR-0005, ADR-0013).

They come from docs/api-notes-anthropic.md and docs/api-notes-openai.md. The
daily_cost view prices usage with them; a model with no price is unpriced,
never free.
"""

from typing import Any


def seed_price_table() -> list[dict[str, Any]]:
    """Seed price_table from researched pricing.

    Prices are USD per million tokens, split by token class. They were
    researched on 2026-10-14, and neither provider publishes when a price
    took effect. They apply from 2026-09-01, where the simulator's history
    and the backtest begin (#46), so no usage there is unpriced.
    """
    effective_from = "2026-09-01"

    # Anthropic pricing (from docs/api-notes-anthropic.md, researched 2026-10-14)
    anthropic_prices = {
        "claude-opus-5-5": {
            "input_uncached": 4.00,
            "input_cached": 0.20,
            "cache_creation": 5.00,
            "output": 20.00,
        },
        "claude-opus-5": {
            "input_uncached": 5.00,
            "input_cached": 0.50,
            "cache_creation": 6.25,
            "output": 25.00,
        },
        "claude-sonnet-5": {
            "input_uncached": 2.00,
            "input_cached": 0.20,
            "cache_creation": 2.50,
            "output": 10.00,
        },
        "claude-sonnet-4.6": {
            "input_uncached": 3.00,
            "input_cached": 0.30,
            "cache_creation": 3.75,
            "output": 15.00,
        },
        "claude-haiku-5-5": {
            "input_uncached": 0.10,
            "input_cached": 0.01,
            "cache_creation": 0.125,
            "output": 0.50,
        },
        "claude-haiku-4.5": {
            "input_uncached": 1.00,
            "input_cached": 0.10,
            "cache_creation": 1.25,
            "output": 5.00,
        },
    }

    # OpenAI pricing (from docs/api-notes-openai.md, researched 2026-10-14)
    openai_prices = {
        "gpt-4o": {
            "input_uncached": 2.50,
            "input_cached": 1.25,
            "cache_creation": 2.50,
            "output": 10.00,
        },
        "gpt-4o-mini": {
            "input_uncached": 0.15,
            "input_cached": 0.075,
            "cache_creation": 0.15,
            "output": 0.60,
        },
        "o3-mini": {
            "input_uncached": 1.10,
            "input_cached": 0.55,
            "cache_creation": 1.10,
            "output": 4.40,
        },
    }

    rows: list[dict[str, Any]] = []
    for provider, prices in (("anthropic", anthropic_prices), ("openai", openai_prices)):
        for model, classes in prices.items():
            for token_class, usd_per_million in classes.items():
                rows.append(
                    {
                        "provider": provider,
                        "model": model,
                        "token_class": token_class,
                        "usd_per_million": usd_per_million,
                        "effective_from": effective_from,
                    }
                )
    return rows
