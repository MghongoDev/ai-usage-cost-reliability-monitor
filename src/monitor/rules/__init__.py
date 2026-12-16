"""Rules and the alert lifecycle.

The `rules` command evaluates the rules listed in rules.yaml (issue #39,
ADR-0003):
- config: loads and validates rules.yaml.
- registry: the rule types rules.yaml may name.
- engine: applies one evaluation of a rule to its alerts in alert_event.
- lifecycle: the pure state machine, pending -> firing -> resolved.
- notify: notice text and the console and Slack sinks.
- governance: the key-naming rule.
- anomaly: the per-key usage anomaly rule (#40, ADR-0006).

Older rule functions not yet on the engine, and the tickets that move them:
- new_entity, absence: #41, #42
- slo.burn: #45
- budget.projection (rules.alert): #44
"""

from monitor.rules.anomaly import robust_z_rule
from monitor.rules.governance import governance_naming
from monitor.rules.lifecycle import STATE_FIRING, STATE_PENDING, STATE_RESOLVED
from monitor.rules.remaining import (
    absence_rule,
    new_entity_rule,
    slo_burn_rule,
)

__all__ = [
    "robust_z_rule",
    "absence_rule",
    "governance_naming",
    "new_entity_rule",
    "slo_burn_rule",
    "STATE_PENDING",
    "STATE_FIRING",
    "STATE_RESOLVED",
]
