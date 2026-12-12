"""The alert lifecycle as a pure function of one evaluation (issue #39, ADR-0003).

`step` takes an alert's stored state, whether its rule's condition holds in
this evaluation, the time and the rule's policy. It returns the new state and
at most one notice for the operator:

- An alert is `pending` until its condition has held for `for_evaluations`
  evaluations in a row, then `firing`, which sends a fire notice.
- No fire notice goes out less than `cooldown` after the last notice for the
  same fingerprint, so a flapping condition does not notify twice. An alert
  held back this way sends its fire notice on the first evaluation after the
  cooldown ends.
- While firing, a reminder goes out each `reminder_interval` after the last
  notice.
- A firing alert is `resolved` after its condition has been false for
  `resolve_after` evaluations in a row. That sends a resolve notice if the
  operator was told about this episode; otherwise it resolves silently.
- A pending alert whose condition clears never notifies. It goes back to its
  previous resolved state, or disappears if it never fired.

An episode runs from the first true evaluation to the resolve. The operator
has been told about it when a notice was sent at or after its start.

There is no I/O here; the engine loads and stores state around it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal

AlertStateName = Literal["pending", "firing", "resolved"]
NoticeKind = Literal["fire", "reminder", "resolve"]

STATE_PENDING: AlertStateName = "pending"
STATE_FIRING: AlertStateName = "firing"
STATE_RESOLVED: AlertStateName = "resolved"


@dataclass(frozen=True)
class Policy:
    """A rule's lifecycle settings: how long a condition must hold or clear,
    and how often to notify."""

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

    state: AlertStateName
    first_fired_at: datetime
    true_streak: int = 0
    clear_streak: int = 0
    fire_count: int = 0
    last_notified_at: datetime | None = None
    resolved_at: datetime | None = None

    @property
    def announced(self) -> bool:
        """Whether a notice has gone out during the current episode."""
        return self.last_notified_at is not None and self.last_notified_at >= self.first_fired_at


def step(
    prev: AlertState | None,
    condition: bool,
    now: datetime,
    policy: Policy,
) -> tuple[AlertState | None, NoticeKind | None]:
    """Advance an alert by one evaluation. See the module docstring."""
    if prev is None or prev.state == STATE_RESOLVED:
        if not condition:
            return prev, None
        started = AlertState(
            state=STATE_PENDING,
            first_fired_at=now,
            true_streak=1,
            fire_count=prev.fire_count if prev else 0,
            last_notified_at=prev.last_notified_at if prev else None,
            resolved_at=prev.resolved_at if prev else None,
        )
        return _maybe_fire(started, now, policy)

    if prev.state == STATE_PENDING:
        if not condition:
            if prev.fire_count == 0:
                return None, None
            return replace(prev, state=STATE_RESOLVED, true_streak=0), None
        return _maybe_fire(replace(prev, true_streak=prev.true_streak + 1), now, policy)

    # Firing.
    if condition:
        current = replace(prev, true_streak=prev.true_streak + 1, clear_streak=0)
        if not current.announced:
            return _announce(current, now, policy)
        if _due(current.last_notified_at, policy.reminder_interval, now):
            return replace(current, last_notified_at=now), "reminder"
        return current, None

    current = replace(prev, true_streak=0, clear_streak=prev.clear_streak + 1)
    if current.clear_streak < policy.resolve_after:
        return current, None
    resolved = replace(current, state=STATE_RESOLVED, resolved_at=now)
    if not current.announced:
        return resolved, None
    return replace(resolved, last_notified_at=now), "resolve"


def _maybe_fire(
    pending: AlertState, now: datetime, policy: Policy
) -> tuple[AlertState, NoticeKind | None]:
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
    return _announce(firing, now, policy)


def _announce(
    firing: AlertState, now: datetime, policy: Policy
) -> tuple[AlertState, NoticeKind | None]:
    """Send the fire notice, unless the last notice is inside the cooldown."""
    last = firing.last_notified_at
    if last is not None and now - last < policy.cooldown:
        return firing, None
    return replace(firing, last_notified_at=now), "fire"


def _due(last: datetime | None, interval: timedelta | None, now: datetime) -> bool:
    return interval is not None and last is not None and now - last >= interval
