from __future__ import annotations

import math
from dataclasses import dataclass

from landfall.analysis.latency import LatencyStats

WEIGHTS = {
    "newcomer": 45,
    "latency": 25,
    "gate": 15,
    "ai": 15,
}

AI_SCORES = {
    "allowed": 1.00,
    "allowed_with_disclosure": 0.90,
    "unknown": 0.60,
    "conditional": 0.55,
    "banned": 0.00,
}

GATE_SCORES = {
    "none": 1.00,
    "checkbox_acknowledgement": 0.70,
    "comment_claim": 0.55,
    "unclear": 0.55,
    "assignment_required": 0.35,
    "maintainer_invite_only": 0.05,
}

BANNED_CAP = 30

VERDICT_BANDS = (
    (75, "landable"),
    (55, "worth_a_try"),
    (35, "long_shot"),
    (0, "dont"),
)


@dataclass(frozen=True)
class Component:
    weight: int
    value: float | None
    present: bool


@dataclass(frozen=True)
class ScoreResult:
    total: int
    verdict: str
    confidence: str
    components: dict[str, Component]
    weight_denominator: int
    caps_applied: list[str]
    why: str


def wilson_lower_bound(k: int, n: int, z: float = 1.96) -> float | None:
    if n <= 0:
        return None
    phat = k / n
    denominator = 1 + z * z / n
    centre = phat + z * z / (2 * n)
    margin = z * math.sqrt(
        phat * (1 - phat) / n + z * z / (4 * n * n)
    )
    lower = (centre - margin) / denominator
    return max(0.0, min(1.0, lower))


def latency_curve(days: float) -> float:
    if days <= 2:
        return 1.00
    if days <= 7:
        return 1.00 - 0.25 * (days - 2) / 5
    if days <= 21:
        return 0.75 - 0.35 * (days - 7) / 14
    if days <= 60:
        return 0.40 - 0.30 * (days - 21) / 39
    return 0.10


def newcomer_component(landings: int, total_merged_prs: int) -> float | None:
    if total_merged_prs <= 0:
        return None
    volume = min(1.0, math.log1p(landings) / math.log1p(100))
    rate = wilson_lower_bound(landings, total_merged_prs)
    if rate is None:
        return None
    return 0.65 * volume + 0.35 * rate


def latency_component(median_days: float | None, p90_days: float | None) -> float | None:
    if median_days is None or p90_days is None:
        return None
    return 0.40 * latency_curve(median_days) + 0.60 * latency_curve(p90_days)


def ai_component(stance: str | None) -> float | None:
    if stance is None:
        return None
    return AI_SCORES[stance]


def gate_component(gate: str | None) -> float | None:
    if gate is None:
        return None
    return GATE_SCORES[gate]


def verdict_for(total: int) -> str:
    for floor, verdict in VERDICT_BANDS:
        if total >= floor:
            return verdict
    return "dont"


def compute_score(
    *,
    newcomer_landings: int,
    total_merged_prs: int,
    latency: LatencyStats,
    effective_days: int,
    latency_fallback: bool = False,
    ai_stance: str | None = None,
    ai_source: str | None = None,
    gate: str | None = None,
    gate_source: str | None = None,
    anonymous: bool = False,
    newcomer_estimate: bool = False,
) -> ScoreResult:
    newcomer_value = newcomer_component(newcomer_landings, total_merged_prs)
    latency_value = (
        latency_component(latency.median_days, latency.p90_days)
        if latency.sample_size > 0
        else None
    )
    ai_value = ai_component(ai_stance)
    gate_value = gate_component(gate)

    components = {
        "newcomer": Component(
            WEIGHTS["newcomer"], newcomer_value, newcomer_value is not None
        ),
        "latency": Component(
            WEIGHTS["latency"], latency_value, latency_value is not None
        ),
        "gate": Component(
            WEIGHTS["gate"], gate_value, gate_value is not None
        ),
        "ai": Component(WEIGHTS["ai"], ai_value, ai_value is not None),
    }
    present = [component for component in components.values() if component.present]
    weight_denominator = sum(component.weight for component in present)
    if weight_denominator:
        weighted = sum(
            component.weight * (component.value or 0.0)
            for component in present
        )
        total = int(round(100 * weighted / weight_denominator))
    else:
        total = 0

    caps_applied: list[str] = []
    if ai_stance == "banned":
        total = min(total, BANNED_CAP)
        caps_applied.append("banned")

    small_latency_sample = 0 < latency.sample_size < 5
    used_fallback = (
        latency_fallback
        or ai_source == "heuristic"
        or gate_source == "heuristic"
    )
    signals = [
        not newcomer_estimate,
        len(present) >= 3,
        total_merged_prs >= 30,
        not small_latency_sample and not used_fallback,
    ]
    false_count = sum(1 for signal in signals if not signal)
    if false_count == 0:
        confidence = "high"
    elif false_count == 1:
        confidence = "medium"
    else:
        confidence = "low"
    if anonymous:
        confidence = "low"

    share = newcomer_landings / total_merged_prs if total_merged_prs else 0.0
    why = _why(
        newcomer_landings,
        total_merged_prs,
        latency,
        effective_days,
        share,
        newcomer_estimate,
    )

    return ScoreResult(
        total=total,
        verdict=verdict_for(total),
        confidence=confidence,
        components=components,
        weight_denominator=weight_denominator,
        caps_applied=caps_applied,
        why=why,
    )


def _why(
    newcomer_landings: int,
    total_merged_prs: int,
    latency: LatencyStats,
    effective_days: int,
    share: float,
    newcomer_estimate: bool,
) -> str:
    if newcomer_estimate:
        noun = "author" if newcomer_landings == 1 else "authors"
        return (
            f"Estimate: {newcomer_landings} first-time {noun} confirmed "
            f"in {effective_days} days. "
            "PR search results or author histories were incomplete."
        )
    if total_merged_prs == 0:
        return (
            f"No merged pull requests in the last {effective_days} days; "
            "there is nothing to measure."
        )
    if newcomer_landings == 0:
        return (
            f"None of the {total_merged_prs} merged pull requests in the last "
            f"{effective_days} days came from a first-time author."
        )

    noun = "author" if newcomer_landings == 1 else "authors"
    median = latency.median_days if latency.median_days is not None else 0.0
    text = (
        f"{newcomer_landings} first-time {noun} landed in {effective_days} days "
        f"at a {median:.1f}-day median."
    )
    if latency.p90_days is not None and latency.p90_days > 21:
        text += f" The slowest tenth took {latency.p90_days:.0f} days."
    elif latency.sample_size < 5:
        plural = "pull request" if latency.sample_size == 1 else "pull requests"
        text += (
            f" The latency sample is only {latency.sample_size} {plural}."
        )
    else:
        text += f" First-timers were {share:.1%} of merged work."
    return text
