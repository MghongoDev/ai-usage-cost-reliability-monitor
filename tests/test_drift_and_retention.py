"""Schema drift stays visible and raw payloads do not grow forever (#36).

A collector run stores how many unknown response fields it saw, and every
page it fetched lands in raw_payload. The prune-raw command deletes raw
payloads older than the retention period, and runs on every cycle.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.collectors.base import RawPage
from monitor.config import settings
from monitor.db.upsert import run_collection

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


class DriftingSource:
    """A source whose two usage pages carry fields the normalizer does not know."""

    provider = "anthropic"
    usage_endpoint = "/v1/organizations/usage_report/messages"
    cost_endpoint = "/v1/organizations/cost_report"
    keys_endpoint = "/v1/organizations/api_keys"

    def __init__(self, **_: Any) -> None:
        self.raw_pages: list[RawPage] = []

    def fetch_usage(
        self, window: tuple[str | int, str | int], bucket_width: str = "1h"
    ) -> tuple[list[dict[str, Any]], int]:
        self.raw_pages = [
            RawPage(self.usage_endpoint, {"starting_at": window[0]}, {"data": [], "page": 1}),
            RawPage(
                self.usage_endpoint,
                {"starting_at": window[0], "page": "page_MjQ="},
                {"data": [], "page": 2},
            ),
        ]
        return [], 3

    def fetch_costs(self, window: tuple[str | int, str | int]) -> tuple[list[dict[str, Any]], int]:
        self.raw_pages = []
        return [], 0

    def list_keys(self) -> list[dict[str, Any]]:
        return []


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cli, "_engine", None)
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE usage_fact, collector_run, raw_payload"))
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE usage_fact, collector_run, raw_payload"))
    engine.dispose()


def test_run_collection_stores_the_unknown_field_count(db) -> None:
    window = ("2026-12-15T00:00:00Z", "2026-12-16T00:00:00Z")
    with db.begin() as conn:
        run_collection(conn, DriftingSource(), window, now=NOW)
    with db.connect() as conn:
        stored = conn.execute(text("SELECT unknown_fields FROM collector_run")).scalar_one()
    assert stored == 3


def test_run_collection_logs_unknown_fields(db, caplog: pytest.LogCaptureFixture) -> None:
    window = ("2026-12-15T00:00:00Z", "2026-12-16T00:00:00Z")
    with caplog.at_level(logging.WARNING), db.begin() as conn:
        run_collection(conn, DriftingSource(), window, now=NOW)
    assert any("3 unknown" in r.getMessage() for r in caplog.records)


def test_run_collection_stores_every_page(db) -> None:
    window = ("2026-12-15T00:00:00Z", "2026-12-16T00:00:00Z")
    with db.begin() as conn:
        run_collection(conn, DriftingSource(), window, now=NOW)
    with db.connect() as conn:
        pages = conn.execute(text("SELECT params, body FROM raw_payload ORDER BY id")).fetchall()
    assert [p.body["page"] for p in pages] == [1, 2]
    assert pages[1].params["page"] == "page_MjQ="


def test_backfill_stores_the_unknown_field_count(db, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_usage_source", lambda provider: DriftingSource())
    monkeypatch.setattr(cli, "_utcnow", lambda: NOW)
    result = CliRunner().invoke(cli.app, ["backfill", "--days", "1"])
    assert result.exit_code == 0, result.output
    with db.connect() as conn:
        counts = conn.execute(text("SELECT unknown_fields FROM collector_run")).scalars().all()
    assert counts == [3, 3]


def _insert_payload(conn: Any, fetched_at: datetime, marker: str) -> None:
    conn.execute(
        text(
            "INSERT INTO raw_payload (provider, endpoint, params, body, fetched_at) "
            "VALUES ('anthropic', '/x', '{}', CAST(:body AS jsonb), :fetched_at)"
        ),
        {"body": f'{{"marker": "{marker}"}}', "fetched_at": fetched_at},
    )


def _markers(db: Any) -> set[str]:
    with db.connect() as conn:
        bodies = conn.execute(text("SELECT body FROM raw_payload")).scalars().all()
    return {body["marker"] for body in bodies}


def test_prune_raw_deletes_payloads_older_than_the_retention_period(
    db, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "_utcnow", lambda: NOW)
    with db.begin() as conn:
        _insert_payload(conn, NOW - timedelta(days=20), "old")
        _insert_payload(conn, NOW - timedelta(days=14, minutes=1), "just-expired")
        _insert_payload(conn, NOW - timedelta(days=13), "recent")

    result = CliRunner().invoke(cli.app, ["prune-raw"])

    assert result.exit_code == 0, result.output
    assert "deleted 2" in result.output
    assert _markers(db) == {"recent"}


def test_prune_raw_reads_the_retention_period_from_settings(
    db, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "_utcnow", lambda: NOW)
    monkeypatch.setattr(cli.config.settings, "raw_payload_retention_days", 30)
    with db.begin() as conn:
        _insert_payload(conn, NOW - timedelta(days=20), "old")
        _insert_payload(conn, NOW - timedelta(days=31), "older")

    result = CliRunner().invoke(cli.app, ["prune-raw"])

    assert result.exit_code == 0, result.output
    assert _markers(db) == {"old"}
