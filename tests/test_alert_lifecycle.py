"""The alert lifecycle, one evaluation at a time (issue #39, ADR-0003).

Each test walks an alert through a sequence of evaluations and checks the
state it ends in and the notices an operator would receive.
"""

from datetime import UTC, datetime, timedelta

from monitor.rules.lifecycle import AlertState, Policy, step

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
CYCLE = timedelta(minutes=15)

POLICY = Policy(
    for_evaluations=2,
    resolve_after=3,
    cooldown=timedelta(hours=1),
    reminder_interval=timedelta(hours=4),
)


def _run(conditions: list[bool], policy: Policy = POLICY, start: AlertState | None = None):
    """Evaluate one condition per 15-minute cycle; return final state and notice kinds."""
    state = start
    notices: list[tuple[int, str]] = []
    for i, condition in enumerate(conditions):
        state, notice = step(state, condition, T0 + i * CYCLE, policy)
        if notice is not None:
            notices.append((i, notice))
    return state, notices


def test_nothing_happens_while_the_condition_is_false() -> None:
    state, notices = _run([False, False])
    assert state is None
    assert notices == []


def test_alert_is_pending_until_the_condition_holds_for_evaluations() -> None:
    state, notices = _run([True])
    assert state is not None and state.state == "pending"
    assert notices == []


def test_alert_fires_once_after_for_evaluations_true_in_a_row() -> None:
    state, notices = _run([True, True, True, True])
    assert state is not None and state.state == "firing"
    assert notices == [(1, "fire")]


def test_since_when_is_the_first_true_evaluation() -> None:
    state, _ = _run([True, True])
    assert state is not None and state.first_fired_at == T0


def test_a_pending_alert_that_clears_never_notifies() -> None:
    state, notices = _run([True, False, True, False])
    assert notices == []
    assert state is None


def test_firing_alert_resolves_only_after_resolve_after_false_evaluations() -> None:
    state, notices = _run([True, True, False, False])
    assert state is not None and state.state == "firing"
    state, notices = _run([True, True, False, False, False])
    assert state is not None and state.state == "resolved"
    assert state.resolved_at == T0 + 4 * CYCLE
    assert notices == [(1, "fire"), (4, "resolve")]


def test_a_true_evaluation_resets_the_clear_streak() -> None:
    state, notices = _run([True, True, False, False, True, False, False])
    assert state is not None and state.state == "firing"
    assert notices == [(1, "fire")]


def test_reminder_is_sent_each_reminder_interval_while_firing() -> None:
    # Fires at cycle 1; 4h later is cycle 17; 8h later is cycle 33.
    _, notices = _run([True] * 34)
    assert notices == [(1, "fire"), (17, "reminder"), (33, "reminder")]


def test_no_reminders_when_the_interval_is_unset() -> None:
    policy = Policy(for_evaluations=1, resolve_after=1, cooldown=timedelta(0))
    _, notices = _run([True] * 40, policy=policy)
    assert notices == [(0, "fire")]


def test_refiring_within_the_cooldown_does_not_send_a_new_fire_notice() -> None:
    # Fire at 0, resolve at 1, true again at 2: 30 minutes after the resolve
    # notice, inside the 1h cooldown, so the alert fires silently.
    policy = Policy(for_evaluations=1, resolve_after=1, cooldown=timedelta(hours=1))
    state, notices = _run([True, False, True], policy=policy)
    assert state is not None and state.state == "firing"
    assert notices == [(0, "fire"), (1, "resolve")]


def test_refiring_after_the_cooldown_sends_a_fire_notice() -> None:
    policy = Policy(for_evaluations=1, resolve_after=1, cooldown=timedelta(minutes=30))
    _, notices = _run([True, False, False, False, True], policy=policy)
    assert notices == [(0, "fire"), (1, "resolve"), (4, "fire")]


def test_a_refire_held_by_the_cooldown_is_announced_when_the_cooldown_ends() -> None:
    # Resolve notice at cycle 1 (12:15); the alert fires again at cycle 2,
    # inside the 1h cooldown; the fire notice goes out at cycle 5 (13:15).
    policy = Policy(for_evaluations=1, resolve_after=1, cooldown=timedelta(hours=1))
    _, notices = _run([True, False, True, True, True, True, True], policy=policy)
    assert notices == [(0, "fire"), (1, "resolve"), (5, "fire")]


def test_reminders_count_from_the_delayed_fire_notice() -> None:
    policy = Policy(
        for_evaluations=1,
        resolve_after=1,
        cooldown=timedelta(hours=1),
        reminder_interval=timedelta(hours=1),
    )
    _, notices = _run([True, False] + [True] * 8, policy=policy)
    assert notices == [(0, "fire"), (1, "resolve"), (5, "fire"), (9, "reminder")]


def test_an_unannounced_refire_that_clears_sends_no_resolve_notice() -> None:
    # The operator was never told the alert came back, so no second RESOLVED.
    policy = Policy(for_evaluations=1, resolve_after=1, cooldown=timedelta(hours=1))
    state, notices = _run([True, False, True, False], policy=policy)
    assert notices == [(0, "fire"), (1, "resolve")]
    assert state is not None and state.state == "resolved"


def test_a_resolved_alert_that_comes_back_starts_a_new_episode() -> None:
    policy = Policy(for_evaluations=1, resolve_after=1, cooldown=timedelta(0))
    state, _ = _run([True, False, False, True], policy=policy)
    assert state is not None
    assert state.state == "firing"
    assert state.first_fired_at == T0 + 3 * CYCLE
    assert state.resolved_at is None
    assert state.fire_count == 2


def test_a_resolved_alert_stays_resolved_while_the_condition_is_false() -> None:
    policy = Policy(for_evaluations=1, resolve_after=1, cooldown=timedelta(0))
    state, notices = _run([True, False, False, False], policy=policy)
    assert state is not None and state.state == "resolved"
    assert state.resolved_at == T0 + CYCLE
    assert notices == [(0, "fire"), (1, "resolve")]
