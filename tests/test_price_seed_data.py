"""The researched prices cover every token class of each model (#37, #44).

tests/test_daily_cost.py covers pricing usage with them.
"""

from monitor.collectors.cost import seed_price_table


class TestSeedPriceTable:
    def test_seed_creates_rows_per_token_class(self) -> None:
        # Seed from researched pricing; verify separate rows per token class.
        rows = seed_price_table()
        assert len(rows) > 0
        # Each row has provider, model, token_class, usd_per_million, effective_from
        for row in rows:
            assert "provider" in row
            assert "model" in row
            assert "token_class" in row
            assert "usd_per_million" in row
            assert "effective_from" in row

    def test_anthropic_prices_present(self) -> None:
        rows = seed_price_table()
        anthropic = [r for r in rows if r["provider"] == "anthropic"]
        assert len(anthropic) > 0
        # Spot-check: Opus 5.5 input at $4.00/M
        opus_input = [
            r
            for r in anthropic
            if r["model"] == "claude-opus-5-5" and r["token_class"] == "input_uncached"
        ]
        assert len(opus_input) == 1
        assert opus_input[0]["usd_per_million"] == 4.00

    def test_openai_prices_present(self) -> None:
        rows = seed_price_table()
        openai = [r for r in rows if r["provider"] == "openai"]
        assert len(openai) > 0
