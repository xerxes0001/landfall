from __future__ import annotations

import pytest

from landfall.analysis.latency import LatencyStats
from landfall.analysis.score import (
    AI_SCORES,
    GATE_SCORES,
    ai_component,
    compute_score,
    gate_component,
    latency_component,
    latency_curve,
    newcomer_component,
    verdict_for,
    wilson_lower_bound,
)


def stats(median=4.2, p90=19.5, n=11) -> LatencyStats:
    return LatencyStats(
        sample_size=n,
        median_days=median,
        p90_days=p90,
        min_days=0.1,
        max_days=41.0,
    )


def test_wilson_lower_bound_against_hand_computed_values():
    assert wilson_lower_bound(2, 4) == pytest.approx(0.150, abs=1e-3)
    assert wilson_lower_bound(150, 400) == pytest.approx(0.329, abs=1e-3)
    assert wilson_lower_bound(0, 10) == pytest.approx(0.0)
    assert wilson_lower_bound(10, 10) == pytest.approx(0.722, abs=1e-3)


def test_wilson_lower_bound_is_missing_when_there_is_no_sample():
    assert wilson_lower_bound(0, 0) is None


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        (0.0, 1.0),
        (2.0, 1.0),
        (4.5, 0.875),
        (7.0, 0.75),
        (14.0, 0.575),
        (21.0, 0.40),
        (60.0, 0.10),
        (61.0, 0.10),
        (400.0, 0.10),
    ],
)
def test_latency_curve_boundaries(days, expected):
    assert latency_curve(days) == pytest.approx(expected)


def test_newcomer_component_matches_the_worked_example():
    value = newcomer_component(11, 124)

    assert value == pytest.approx(0.3676, abs=1e-3)


def test_latency_component_matches_the_worked_example():
    value = latency_component(4.2, 19.5)

    assert value == pytest.approx(0.6185, abs=1e-3)


def test_partial_score_renormalises_over_the_two_present_components():
    result = compute_score(
        newcomer_landings=11,
        total_merged_prs=124,
        latency=stats(),
        effective_days=90,
    )

    assert result.weight_denominator == 70
    assert result.components["newcomer"].value == pytest.approx(0.3676, abs=1e-3)
    assert result.components["latency"].value == pytest.approx(0.6185, abs=1e-3)
    assert result.components["gate"].present is False
    assert result.components["ai"].present is False
    assert result.total == round(
        100 * (45 * result.components["newcomer"].value + 25 * result.components["latency"].value) / 70
    )
    assert result.verdict == "long_shot"
    assert result.confidence == "medium"


def test_zero_newcomers_with_no_latency_sample_still_produces_a_score():
    result = compute_score(
        newcomer_landings=0,
        total_merged_prs=10,
        latency=LatencyStats(0, None, None, None, None),
        effective_days=90,
    )

    assert result.weight_denominator == 45
    assert result.total == 0
    assert result.verdict == "dont"
    assert result.confidence == "low"


def test_zero_merged_prs_produces_an_honest_zero():
    result = compute_score(
        newcomer_landings=0,
        total_merged_prs=0,
        latency=LatencyStats(0, None, None, None, None),
        effective_days=90,
    )

    assert result.total == 0
    assert result.verdict == "dont"
    assert "No merged pull requests" in result.why


@pytest.mark.parametrize(
    ("score", "band"),
    [
        (100, "landable"),
        (75, "landable"),
        (74, "worth_a_try"),
        (55, "worth_a_try"),
        (54, "long_shot"),
        (35, "long_shot"),
        (34, "dont"),
        (0, "dont"),
    ],
)
def test_verdict_bands(score, band):
    assert verdict_for(score) == band


def test_ai_stance_component_values_match_the_table():
    assert AI_SCORES == {
        "allowed": 1.00,
        "allowed_with_disclosure": 0.90,
        "unknown": 0.60,
        "conditional": 0.55,
        "banned": 0.00,
    }
    for stance, expected in AI_SCORES.items():
        assert ai_component(stance) == expected
    assert ai_component(None) is None


def test_three_present_components_renormalise_to_85():
    result = compute_score(
        newcomer_landings=11,
        total_merged_prs=124,
        latency=stats(),
        effective_days=90,
        ai_stance="conditional",
        ai_source="model",
    )

    newcomer = result.components["newcomer"].value
    latency = result.components["latency"].value
    assert result.components["ai"].present is True
    assert result.components["ai"].value == 0.55
    assert result.components["gate"].present is False
    assert result.weight_denominator == 85
    assert result.components["ai"].weight == 15
    assert result.total == round(100 * (45 * newcomer + 25 * latency + 15 * 0.55) / 85)
    assert result.caps_applied == []


def test_gate_component_values_match_the_table():
    assert GATE_SCORES == {
        "none": 1.00,
        "checkbox_acknowledgement": 0.70,
        "comment_claim": 0.55,
        "unclear": 0.55,
        "assignment_required": 0.35,
        "maintainer_invite_only": 0.05,
    }
    for gate, expected in GATE_SCORES.items():
        assert gate_component(gate) == expected
    assert gate_component(None) is None


def test_four_present_components_renormalise_to_100():
    result = compute_score(
        newcomer_landings=11,
        total_merged_prs=124,
        latency=stats(),
        effective_days=90,
        ai_stance="conditional",
        ai_source="model",
        gate="comment_claim",
        gate_source="model",
    )

    newcomer = result.components["newcomer"].value
    latency = result.components["latency"].value
    assert result.components["gate"].present is True
    assert result.components["gate"].value == 0.55
    assert result.components["gate"].weight == 15
    assert result.weight_denominator == 100
    assert result.total == round(
        100
        * (
            45 * newcomer
            + 25 * latency
            + 15 * 0.55
            + 15 * 0.55
        )
        / 100
    )


def test_gate_heuristic_source_lowers_confidence_one_step():
    kwargs = dict(
        newcomer_landings=11,
        total_merged_prs=124,
        latency=stats(),
        effective_days=90,
        ai_stance="allowed",
        ai_source="model",
        gate="none",
    )
    model_gate = compute_score(**kwargs, gate_source="model")
    heuristic_gate = compute_score(**kwargs, gate_source="heuristic")
    assert model_gate.confidence == "high"
    assert heuristic_gate.confidence == "medium"


def test_confidence_high_for_three_components_and_enough_volume():
    result = compute_score(
        newcomer_landings=11,
        total_merged_prs=124,
        latency=stats(),
        effective_days=90,
        ai_stance="allowed",
        ai_source="model",
    )
    assert result.confidence == "high"


def test_partial_history_reduces_confidence_without_reweighting_the_score():
    inputs = dict(
        newcomer_landings=11,
        total_merged_prs=124,
        latency=stats(),
        effective_days=90,
        ai_stance="allowed",
        ai_source="model",
    )
    complete = compute_score(**inputs)
    partial = compute_score(**inputs, newcomer_estimate=True)
    assert complete.confidence == "high"
    assert partial.confidence == "medium"
    assert partial.total == complete.total
    assert partial.verdict == complete.verdict
    assert "Estimate" in partial.why


def test_heuristic_ai_source_marks_confidence_one_step_down():
    result = compute_score(
        newcomer_landings=11,
        total_merged_prs=124,
        latency=stats(),
        effective_days=90,
        ai_stance="allowed",
        ai_source="heuristic",
    )
    assert result.confidence == "medium"


def test_prefilter_source_counts_as_primary_not_fallback():
    result = compute_score(
        newcomer_landings=11,
        total_merged_prs=124,
        latency=stats(),
        effective_days=90,
        ai_stance="unknown",
        ai_source="prefilter",
    )
    assert result.confidence == "high"


def test_anonymous_run_forces_low_confidence():
    result = compute_score(
        newcomer_landings=11,
        total_merged_prs=124,
        latency=stats(),
        effective_days=90,
        ai_stance="allowed",
        ai_source="model",
        anonymous=True,
    )
    assert result.confidence == "low"


def test_banned_ai_policy_caps_total_at_30_even_with_perfect_other_signals():
    result = compute_score(
        newcomer_landings=100,
        total_merged_prs=100,
        latency=stats(median=1.0, p90=1.0, n=100),
        effective_days=90,
        ai_stance="banned",
        ai_source="model",
    )
    assert result.components["newcomer"].value == pytest.approx(0.987, abs=1e-3)
    assert result.components["latency"].value == pytest.approx(1.0)
    assert result.components["ai"].value == 0.0
    assert result.total == 30
    assert result.verdict == "dont"
    assert result.caps_applied == ["banned"]


def test_allowed_ai_policy_uncapped_scores_near_perfect():
    result = compute_score(
        newcomer_landings=100,
        total_merged_prs=100,
        latency=stats(median=1.0, p90=1.0, n=100),
        effective_days=90,
        ai_stance="allowed",
        ai_source="model",
    )
    assert result.total == 99
    assert result.verdict == "landable"
    assert result.caps_applied == []
