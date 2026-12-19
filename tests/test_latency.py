from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from landfall.analysis.latency import compute_latency
from landfall.github.models import PullRequest


def make_pr(number: int, created_days: float, merged_days: float) -> PullRequest:
    created = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=created_days)
    merged = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=merged_days)
    return PullRequest(
        number=number,
        user={"login": f"user{number}", "type": "User"},
        created_at=created,
        merged_at=merged,
    )


def test_median_and_nearest_rank_p90_for_eleven_values():
    prs = [make_pr(i, 0, i) for i in range(1, 12)]

    stats = compute_latency(prs)

    assert stats.sample_size == 11
    assert stats.median_days == pytest.approx(6.0)
    assert stats.p90_days == pytest.approx(10.0)
    assert stats.min_days == pytest.approx(1.0)
    assert stats.max_days == pytest.approx(11.0)


def test_even_sample_median_is_the_mean_of_the_middle_two():
    prs = [make_pr(i, 0, i) for i in range(1, 5)]

    stats = compute_latency(prs)

    assert stats.median_days == pytest.approx(2.5)
    assert stats.p90_days == pytest.approx(4.0)


def test_fractional_days_are_used():
    pr = make_pr(1, 0, 0.5)

    stats = compute_latency([pr])

    assert stats.median_days == pytest.approx(0.5)
    assert stats.p90_days == pytest.approx(0.5)


def test_empty_sample_has_no_numbers():
    stats = compute_latency([])

    assert stats.sample_size == 0
    assert stats.median_days is None
    assert stats.p90_days is None
    assert stats.min_days is None
    assert stats.max_days is None
