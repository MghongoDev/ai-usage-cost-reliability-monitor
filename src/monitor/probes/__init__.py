"""Probe runner and outcome classification.

The provider_health database function turns stored probes into availability,
latency and burn rate (#45, ADR-0014).
"""

from monitor.probes.classify import classify_outcome

__all__ = ["classify_outcome"]
