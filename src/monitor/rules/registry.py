"""Rule types the rules file may name (issue #39, ADR-0003).

Each type is a function `(conn, params, now) -> list[Finding]` that returns
the subjects whose condition holds now. Adding a rule type means adding it
here and listing a rule of that type, with its runbook, in `rules.yaml`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import Connection

from monitor.rules.anomaly import robust_z_rule
from monitor.rules.budget import budget_projection_rule
from monitor.rules.engine import Finding
from monitor.rules.governance import governance_naming, key_owner
from monitor.rules.inventory import dormant_key_rule, new_entity_rule, unused_key
from monitor.rules.self_check import absence_rule, probe_cap_rule
from monitor.rules.slo import slo_burn_rule

RuleFunction = Callable[[Connection, dict[str, Any], datetime], list[Finding]]

RULE_TYPES: dict[str, RuleFunction] = {
    "governance_naming": governance_naming,
    "key_owner": key_owner,
    "robust_z": robust_z_rule,
    "new_entity": new_entity_rule,
    "dormant_key": dormant_key_rule,
    "unused_key": unused_key,
    "budget_projection": budget_projection_rule,
    "slo_burn": slo_burn_rule,
    "absence": absence_rule,
    "probe_cap": probe_cap_rule,
}
