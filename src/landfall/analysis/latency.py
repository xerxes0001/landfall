from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Protocol


class Timestamped(Protocol):
    created_at: datetime
    merged_at: datetime


@dataclass(frozen=True)
class LatencyStats:
    sample_size: int
    median_days: float | None
    p90_days: float | None
    min_days: float | None
    max_days: float | None


def compute_latency(prs: Iterable[Timestamped]) -> LatencyStats:
    values = sorted(
        max(0.0, (pr.merged_at - pr.created_at).total_seconds() / 86400.0)
        for pr in prs
    )
    count = len(values)
    if count == 0:
        return LatencyStats(0, None, None, None, None)

    rank = math.ceil(0.9 * count)
    return LatencyStats(
        sample_size=count,
        median_days=statistics.median(values),
        p90_days=values[rank - 1],
        min_days=values[0],
        max_days=values[-1],
    )
