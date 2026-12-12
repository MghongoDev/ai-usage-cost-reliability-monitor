"""The `rules` command runs the alert lifecycle end to end (issue #39, ADR-0003).

The governance naming rule is the proof: a badly named key in the inventory
fires an alert after `for_evaluations` cycles, a new process sends nothing
new, and renaming the key resolves the alert with a resolve notice.

These tests run against the configured Postgres (DATABASE_URL).
"""

import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import settings
from monitor.rules import registry

DATABASE_URL = settings.database_url
DASHBOARD = "http://grafana.test/d/overview"
RUNBOOKS = "https://runbooks.test/"

RULES = """\
rules:
  - id: governance.key_naming
    type: governance_naming
    severity: warning
    summary: API key name breaks the naming convention
    params:
      pattern: "^[a-z0-9_-]+$"
    for_evaluations: 2
    resolve_after: 2
    cooldown: 30m
    reminder_interval: 24h
    runbook: governance-key-naming.md
"""


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cli.config.settings, "database_url", DATABASE_URL)
    monkeypatch.setattr(cli.config.settings, "slack_webhook_url", "")
    monkeypatch.setattr(cli.config.settings, "dashboard_url", DASHBOARD)
    monkeypatch.setattr(cli.config.settings, "runbook_base_url", RUNBOOKS)
    monkeypatch.setattr(cli, "_engine", None)
    engine = create_engine(DATABASE_URL)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE key_inventory, alert_event"))
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE key_inventory, alert_event"))
    engine.dispose()


@pytest.fixture()
def rules_file(tmp_path: Path) -> Path:
    path = tmp_path / "rules.yaml"
    path.write_text(RULES)
    return path


def _snapshot(engine, day: date, name: str, key: str = "apikey_01") -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO key_inventory (provider, snapshot_date, api_key_id, scope_id, name) "
                "VALUES ('anthropic', :day, :key, 'wrkspc_01', :name)"
            ),
            {"day": day, "key": key, "name": name},
        )


def _rules(rules_file: Path) -> str:
    result = CliRunner().invoke(cli.app, ["rules", "--rules-file", str(rules_file)])
    assert result.exit_code == 0, result.output
    return result.output


def _rules_in_new_process(rules_file: Path) -> str:
    env = {
        **os.environ,
        "DATABASE_URL": DATABASE_URL,
        "SLACK_WEBHOOK_URL": "",
        "DASHBOARD_URL": DASHBOARD,
        "RUNBOOK_BASE_URL": RUNBOOKS,
    }
    done = subprocess.run(
        [sys.executable, "-m", "monitor.cli", "rules", "--rules-file", str(rules_file)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def test_a_bad_key_name_fires_once_after_for_evaluations(db, rules_file: Path) -> None:
    _snapshot(db, date.today(), "Prod Key!")

    first = _rules(rules_file)
    second = _rules(rules_file)
    third = _rules(rules_file)

    assert "[alert]" not in first
    assert second.count("[alert] FIRING: API key name breaks the naming convention") == 1
    assert "where: provider anthropic, scope wrkspc_01, key apikey_01" in second
    assert "'Prod Key!'" in second
    assert f"dashboard: {DASHBOARD}" in second
    assert f"runbook: {RUNBOOKS}governance-key-naming.md" in second
    assert "[alert]" not in third


def test_a_new_process_with_the_same_database_sends_nothing_new(db, rules_file: Path) -> None:
    _snapshot(db, date.today(), "Prod Key!")
    _rules(rules_file)
    assert "[alert] FIRING" in _rules(rules_file)

    assert "[alert]" not in _rules_in_new_process(rules_file)


def test_renaming_the_key_resolves_the_alert_after_resolve_after(db, rules_file: Path) -> None:
    yesterday = date.today() - timedelta(days=1)
    _snapshot(db, yesterday, "Prod Key!")
    _rules(rules_file)
    _rules(rules_file)

    _snapshot(db, date.today(), "prod-key")
    still_firing = _rules(rules_file)
    resolved = _rules(rules_file)
    after = _rules(rules_file)

    assert "[alert]" not in still_firing
    assert resolved.count("[alert] RESOLVED: API key name breaks the naming convention") == 1
    assert "resolved " in resolved
    assert "[alert]" not in after


def test_each_bad_key_is_its_own_alert(db, rules_file: Path) -> None:
    _snapshot(db, date.today(), "Prod Key!", key="apikey_01")
    _snapshot(db, date.today(), "Other Key", key="apikey_02")
    _snapshot(db, date.today(), "fine-key", key="apikey_03")
    _rules(rules_file)
    output = _rules(rules_file)

    assert output.count("[alert] FIRING") == 2
    assert "key apikey_01" in output
    assert "key apikey_02" in output
    assert "key apikey_03" not in output


def test_a_failing_rule_does_not_stop_the_others(
    db, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(conn, params, now):
        raise RuntimeError("boom")

    monkeypatch.setitem(registry.RULE_TYPES, "broken", broken)
    path = tmp_path / "rules.yaml"
    path.write_text(
        RULES.replace("for_evaluations: 2", "for_evaluations: 1")
        + RULES.split("rules:\n", 1)[1]
        .replace("governance.key_naming", "broken.rule")
        .replace("type: governance_naming", "type: broken")
    )
    _snapshot(db, date.today(), "Prod Key!")

    result = CliRunner().invoke(cli.app, ["rules", "--rules-file", str(path)])

    assert result.exit_code == 1
    assert "broken.rule failed: boom" in result.output
    assert "[alert] FIRING" in result.output


def test_evaluating_a_firing_alert_again_updates_its_row(db, rules_file: Path) -> None:
    # Regression: the second evaluation of an alert used to raise KeyError.
    _snapshot(db, date.today(), "Prod Key!")
    for _ in range(4):
        _rules(rules_file)

    with db.connect() as conn:
        row = conn.execute(
            text("SELECT state, true_streak, fire_count, last_evaluated_at FROM alert_event")
        ).one()
    assert row.state == "firing"
    assert row.true_streak == 4
    assert row.fire_count == 1
    assert row.last_evaluated_at is not None
