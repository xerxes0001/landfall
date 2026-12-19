from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone


@dataclass(frozen=True)
class Window:
    requested_days: int
    effective_days: int
    start: date
    end: date
    truncated: bool = False


def resolve_window(requested_days: int, end: date | None = None) -> Window:
    if requested_days <= 0:
        raise ValueError("window must be a positive number of days")
    end_date = end or datetime.now(timezone.utc).date()
    return Window(
        requested_days=requested_days,
        effective_days=requested_days,
        start=end_date - timedelta(days=requested_days),
        end=end_date,
        truncated=False,
    )
