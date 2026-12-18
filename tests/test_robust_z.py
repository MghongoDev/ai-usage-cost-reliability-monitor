"""The robust z-score behind the usage anomaly rule (#40, ADR-0006).

robust_z = 0.6745 * (value - median) / MAD, over the baseline only. MAD is
floored at 5% of the median, and at least 1, so a flat baseline still scores
a spike. Fewer than three baseline points gives no score.

Every expected value below is worked out by hand in its comment.
"""

import pytest

from monitor.rules.anomaly import robust_z


def test_a_clear_spike_scores_far_above_the_threshold() -> None:
    # median 102.5; deviations 2.5, 7.5, 12.5, 2.5 -> MAD 5.0, floored to
    # 5% of 102.5 = 5.125. z = 0.6745 * 897.5 / 5.125 = 118.12.
    assert robust_z(1000, [100, 110, 90, 105]) == pytest.approx(118.12, abs=0.01)


def test_an_ordinary_hour_scores_below_the_threshold() -> None:
    # z = 0.6745 * (108 - 102.5) / 5.125 = 0.72.
    assert robust_z(108, [100, 110, 90, 105]) == pytest.approx(0.72, abs=0.01)


def test_a_flat_baseline_still_scores_a_spike() -> None:
    # MAD is 0; the floor is 5% of 1000 = 50. z = 0.6745 * 49000 / 50 = 661.01.
    assert robust_z(50_000, [1000, 1000, 1000, 1000]) == pytest.approx(661.01, abs=0.01)


def test_a_flat_baseline_scores_an_equal_hour_as_zero() -> None:
    assert robust_z(1000, [1000, 1000, 1000, 1000]) == 0


def test_a_zero_baseline_uses_the_one_token_floor() -> None:
    # median 0, MAD 0, floor 1. z = 0.6745 * 5000 / 1 = 3372.5.
    assert robust_z(5000, [0, 0, 0, 0]) == pytest.approx(3372.5)


@pytest.mark.parametrize("baseline", [[], [100], [100, 110]])
def test_no_score_without_three_baseline_points(baseline: list[float]) -> None:
    assert robust_z(5000, baseline) is None


def test_a_past_spike_in_the_baseline_does_not_hide_the_next() -> None:
    # The mean of 100, 100, 5000, 110 is 1327.5, so a mean-based score would
    # call 1000 below normal. median 105; deviations 5, 5, 4895, 5 -> MAD 5,
    # floored to 5.25. z = 0.6745 * 895 / 5.25 = 114.99.
    assert robust_z(1000, [100, 100, 5000, 110]) == pytest.approx(114.99, abs=0.01)
