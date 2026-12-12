"""The alert lifecycle as a pure function of one evaluation (issue #39, ADR-0003).

`step` takes an alert's stored state, whether its rule's condition holds in
this evaluation, the time and the rule's policy. It returns the new state and
at most one notice for the operator:

- An alert is `pending` until its condition has held for `for_evaluations`
  evaluations in a row, then `firing`, which sends a fire notice.
- While firing, a reminder goes out each `reminder_interval` after the last
  notice.
- A firing alert is `resolved` after its condition has been false for
  `resolve_after` evaluations in a row, which sends a resolve notice.
- A fire notice is withheld when the last notice for the same fingerprint was
  sent less than `cooldown` ago, so a flapping condition does not page twice.
  The alert still fires; the next reminder reports it.
- A pending alert whose condition clears never notifies. It goes back to its
  previous resolved state, or disappears if it never fired.

There is no I/O here; the engine loads and stores state around it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal

STATE_PENDING = "pending"
STATE_FIRING = "firing"
STATE_RESOLVED = "resolved"

Notice = Literal["fire", "reminder", "resolve"]


@dataclass(frozen=True)
class Policy:
    """How long a condition must hold or clear, and how often to notify."""

    for_evaluations: int
    resolve_after: int
    cooldown: timedelta
    reminder_interval: timedelta | None = None


@dataclass(frozen=True)
class AlertState:
    """The lifecycle part of one alert, as stored in `alert_event`.

    `first_fired_at` is "since when": the first true evaluation of the
    current episode, set while the alert is still pending.
    """

    state: str
    first_fired_at: datetime
    true_streak: int = 0
    clear_streak: int = 0
    fire_count: int = 0
    last_notified_at: datetime | None = None
    resolved_at: datetime | None = None


def step(
    prev: AlertState | None,
    condition: bool,
    now: datetime,
    policy: Policy,
) -> tuple[AlertState | None, Notice | None]:
    """Advance an alert by one evaluation. See the module docstring."""
    if prev is None or prev.state == STATE_RESOLVED:
        if not condition:
            return prev, None
        opened = AlertState(
            state=STATE_PENDING,
            first_fired_at=now,
            true_streak=1,
            fire_count=prev.fire_count if prev else 0,
            last_notified_at=prev.last_notified_at if prev else None,
            resolved_at=prev.resolved_at if prev else None,
        )
        return _maybe_fire(opened, now, policy)

    if prev.state == STATE_PENDING:
        if not condition:
            if prev.fire_count == 0:
                return None, None
            return replace(prev, state=STATE_RESOLVED, true_streak=0), None
        return _maybe_fire(replace(prev, true_streak=prev.true_streak + 1), now, policy)

    # Firing.
    if condition:
        current = replace(prev, true_streak=prev.true_streak + 1, clear_streak=0)
        if _due(current.last_notified_at, policy.reminder_interval, now):
            return replace(current, last_notified_at=now), "reminder"
        return current, None

    current = replace(prev, true_streak=0, clear_streak=prev.clear_streak + 1)
    if current.clear_streak >= policy.resolve_after:
        resolved = replace(current, state=STATE_RESOLVED, resolved_at=now, last_notified_at=now)
        return resolved, "resolve"
    return current, None


def _maybe_fire(
    pending: AlertState, now: datetime, policy: Policy
) -> tuple[AlertState, Notice | None]:
    """Promote a pending alert to firing once its streak is long enough."""
    if pending.true_streak < policy.for_evaluations:
        return pending, None
    firing = replace(
        pending,
        state=STATE_FIRING,
        clear_streak=0,
        fire_count=pending.fire_count + 1,
        resolved_at=None,
    )
    if _within(firing.last_notified_at, policy.cooldown, now):
        return firing, None
    return replace(firing, last_notified_at=now), "fire"


def _within(last: datetime | None, window: timedelta, now: datetime) -> bool:
    return last is not None and now - last < window


def _due(last: datetime | None, interval: timedelta | None, now: datetime) -> bool:
    return interval is not None and last is not None and now - last >= interval
