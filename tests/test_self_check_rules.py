"""The monitor's self-check rules, read straight from the database (#42, ADR-0009).

- absence: a collector source has had no successful run within max_age.
- probe_cap: the daily probe spend cap stopped probing today.

Each test writes collector_run or probe_skip rows, then calls the rule
function with a fixed `now`.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text

from monitor.config import settings
from monitor.rules.self_check import absence_rule, probe_cap_rule

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
SOURCES = ["anthropic.usage", "anthropic.cost", "openai.usage", "openai.cost"]
PARAMS = {"sources": SOURCES, "max_age": "1h"}


@pytest.fixture()
def db():
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE collector_run, probe_skip"))
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE collector_run, probe_skip"))
    engine.dispose()


def run(db, source: str, finished: datetime, success: bool = True) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO collector_run (source, window_start, window_end, rows_written,"
                " success, started_at, finished_at)"
                " VALUES (:source, :start, :end, 1, :success, :finished, :finished)"
            ),
            {
                "source": source,
                "start": finished - timedelta(days=2),
                "end": finished,
                "success": success,
                "finished": finished,
            },
        )


def all_fresh(db) -> None:
    for source in SOURCES:
        run(db, source, NOW - timedelta(minutes=10))


def stale_subjects(db, params: dict = PARAMS) -> list[str]:
    with db.connect() as conn:
        return sorted(f.subject for f in absence_rule(conn, params, NOW))


class TestAbsence:
    def test_every_source_with_a_recent_success_is_quiet(self, db) -> None:
        all_fresh(db)
        assert stale_subjects(db) == []

    def test_a_source_whose_last_success_is_older_than_max_age_fires(self, db) -> None:
        for source in SOURCES:
            age = timedelta(hours=2) if source == "openai.usage" else timedelta(minutes=10)
            run(db, source, NOW - age)
        assert stale_subjects(db) == ["openai.usage"]

    def test_a_recent_failed_run_does_not_count_as_fresh(self, db) -> None:
        run(db, "anthropic.usage", NOW - timedelta(hours=3))
        run(db, "anthropic.usage", NOW - timedelta(minutes=5), success=False)
        params = {"sources": ["anthropic.usage"], "max_age": "1h"}
        assert stale_subjects(db, params) == ["anthropic.usage"]

    def test_a_fresh_cost_run_does_not_hide_a_stale_usage_collector(self, db) -> None:
        run(db, "anthropic.usage", NOW - timedelta(hours=3))
        run(db, "anthropic.cost", NOW - timedelta(minutes=5))
        params = {"sources": ["anthropic.usage", "anthropic.cost"], "max_age": "1h"}
        assert stale_subjects(db, params) == ["anthropic.usage"]

    def test_backfill_runs_never_count(self, db) -> None:
        # `monitor backfill` records its runs with source "backfill" (cli.py).
        run(db, "backfill", NOW - timedelta(minutes=5))
        params = {"sources": ["anthropic.usage"], "max_age": "1h"}
        assert stale_subjects(db, params) == ["anthropic.usage"]

    def test_a_listed_source_with_no_runs_fires_as_never(self, db) -> None:
        params = {"sources": ["openai.cost"], "max_age": "1h"}
        with db.connect() as conn:
            [finding] = absence_rule(conn, params, NOW)
        assert finding.subject == "openai.cost"
        assert finding.provider == "openai"
        assert "never" in finding.detail

    def test_the_finding_names_the_last_success(self, db) -> None:
        run(db, "openai.cost", NOW - timedelta(hours=2))
        params = {"sources": ["openai.cost"], "max_age": "1h"}
        with db.connect() as conn:
            [finding] = absence_rule(conn, params, NOW)
        assert finding.detail == (
            "Collector source openai.cost has no successful run within 1h"
            " (last at 2026-12-18T10:00:00+00:00)"
        )

    @pytest.mark.parametrize("params", [{}, {"sources": []}])
    def test_a_rule_with_no_sources_fails_instead_of_checking_nothing(
        self, db, params: dict
    ) -> None:
        with db.connect() as conn, pytest.raises(ValueError, match="sources"):
            absence_rule(conn, params, NOW)


def skip(db, provider: str, at: datetime, reason: str = "spend_cap") -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO probe_skip (provider, skipped_at, reason, spent_usd, cap_usd)"
                " VALUES (:provider, :at, :reason, 0.51, 0.50)"
            ),
            {"provider": provider, "at": at, "reason": reason},
        )


def capped(db, now: datetime = NOW) -> list[str]:
    with db.connect() as conn:
        return sorted(f.subject for f in probe_cap_rule(conn, {}, now))


class TestProbeCap:
    def test_a_cap_skip_today_fires_for_that_provider(self, db) -> None:
        skip(db, "openai", NOW - timedelta(hours=1))
        assert capped(db) == ["openai"]

    def test_a_cap_skip_before_utc_midnight_is_quiet(self, db) -> None:
        skip(db, "openai", datetime(2026, 12, 17, 23, 50, tzinfo=UTC))
        assert capped(db) == []

    def test_an_unpriced_skip_is_not_a_cap_skip(self, db) -> None:
        skip(db, "anthropic", NOW - timedelta(hours=1), reason="unpriced")
        assert capped(db) == []

    def test_the_finding_names_the_spend_and_the_cap(self, db) -> None:
        skip(db, "anthropic", NOW - timedelta(hours=1))
        with db.connect() as conn:
            [finding] = probe_cap_rule(conn, {}, NOW)
        assert finding.provider == "anthropic"
        assert finding.detail == (
            "Probing for anthropic stopped at 2026-12-18T11:00:00+00:00: today's probe"
            " spend $0.51 reached the $0.50 daily cap"
        )
