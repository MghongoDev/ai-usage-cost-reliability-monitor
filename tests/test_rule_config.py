"""Rules load from a YAML file, and a malformed file fails loudly (issue #39, ADR-0003)."""

from datetime import timedelta
from pathlib import Path

import pytest

from monitor.rules.config import RuleConfigError, load_rules

KNOWN = {"governance_naming"}

VALID = """\
rules:
  - id: governance.key_naming
    type: governance_naming
    severity: warning
    summary: API key name breaks the naming convention
    params:
      pattern: "^[a-z0-9_-]+$"
    for_evaluations: 2
    resolve_after: 3
    cooldown: 30m
    reminder_interval: 24h
    runbook: governance-key-naming.md
"""


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "rules.yaml"
    path.write_text(body)
    return path


def test_a_rule_loads_with_its_lifecycle_settings(tmp_path: Path) -> None:
    [rule] = load_rules(_write(tmp_path, VALID), known_types=KNOWN)

    assert rule.id == "governance.key_naming"
    assert rule.type == "governance_naming"
    assert rule.severity == "warning"
    assert rule.params == {"pattern": "^[a-z0-9_-]+$"}
    assert rule.runbook == "governance-key-naming.md"
    assert rule.policy.for_evaluations == 2
    assert rule.policy.resolve_after == 3
    assert rule.policy.cooldown == timedelta(minutes=30)
    assert rule.policy.reminder_interval == timedelta(hours=24)


def test_the_reminder_interval_is_optional(tmp_path: Path) -> None:
    body = VALID.replace("    reminder_interval: 24h\n", "")
    [rule] = load_rules(_write(tmp_path, body), known_types=KNOWN)
    assert rule.policy.reminder_interval is None


@pytest.mark.parametrize("field", ["runbook", "for_evaluations", "resolve_after", "cooldown"])
def test_a_missing_required_field_names_the_rule_and_field(tmp_path: Path, field: str) -> None:
    body = "\n".join(line for line in VALID.splitlines() if not line.startswith(f"    {field}:"))
    with pytest.raises(RuleConfigError, match=rf"governance\.key_naming.*{field}"):
        load_rules(_write(tmp_path, body), known_types=KNOWN)


def test_an_unknown_rule_type_is_rejected(tmp_path: Path) -> None:
    body = VALID.replace("type: governance_naming", "type: nonsense")
    with pytest.raises(RuleConfigError, match="nonsense"):
        load_rules(_write(tmp_path, body), known_types=KNOWN)


@pytest.mark.parametrize("value", ["30", "1w", "-5m", "soon"])
def test_a_bad_duration_is_rejected(tmp_path: Path, value: str) -> None:
    body = VALID.replace("cooldown: 30m", f"cooldown: {value}")
    with pytest.raises(RuleConfigError, match="cooldown"):
        load_rules(_write(tmp_path, body), known_types=KNOWN)


def test_counts_below_one_are_rejected(tmp_path: Path) -> None:
    body = VALID.replace("for_evaluations: 2", "for_evaluations: 0")
    with pytest.raises(RuleConfigError, match="for_evaluations"):
        load_rules(_write(tmp_path, body), known_types=KNOWN)


def test_duplicate_rule_ids_are_rejected(tmp_path: Path) -> None:
    second = VALID.split("rules:\n", 1)[1]
    with pytest.raises(RuleConfigError, match="duplicate"):
        load_rules(_write(tmp_path, VALID + second), known_types=KNOWN)


def test_the_repository_rules_file_loads() -> None:
    from monitor.rules.registry import RULE_TYPES

    rules = load_rules(Path("rules.yaml"), known_types=set(RULE_TYPES))
    assert [r.id for r in rules] == [
        "governance.key_naming",
        "governance.key_owner",
        "usage.anomaly",
        "inventory.new_entity",
        "inventory.dormant_key",
        "governance.unused_key",
        "budget.projection",
        "slo.burn",
        "monitor.collector_stale",
        "monitor.probe_spend_cap",
    ]
    for rule in rules:
        assert (Path("docs/how-to/runbooks") / rule.runbook).is_file()
