from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from landfall.config import Settings
from landfall.report import run_analysis

Runner = Callable[..., Any]
OnStart = Callable[[int, int, str], None]
OnDone = Callable[[int, int, "BatchItem"], None]


@dataclass
class BatchItem:
    repo: str
    result: Any | None = None
    error: str | None = None
    elapsed_seconds: float = 0.0

    @property
    def status(self) -> str:
        if self.result is None:
            return "error"
        if getattr(self.result, "exit_code", 0) == 2:
            return "degraded"
        return "ok"

    @property
    def exit_code(self) -> int:
        if self.result is None:
            return 1
        return int(getattr(self.result, "exit_code", 0) or 0)

    @property
    def document(self) -> Any | None:
        return getattr(self.result, "document", None) if self.result else None

    @property
    def json_path(self) -> Path | None:
        path = getattr(self.result, "json_path", None) if self.result else None
        return Path(path) if path is not None else None


@dataclass
class BatchResult:
    items: list[BatchItem] = field(default_factory=list)

    @property
    def complete(self) -> int:
        return sum(1 for item in self.items if item.status == "ok")

    @property
    def degraded(self) -> int:
        return sum(1 for item in self.items if item.status == "degraded")

    @property
    def failed(self) -> int:
        return sum(1 for item in self.items if item.status == "error")

    @property
    def exit_code(self) -> int:
        if self.failed:
            return 1
        if self.degraded:
            return 2
        return 0


def run_batch(
    repos: Iterable[str],
    *,
    window_days: int = 90,
    out_dir: Path | str = Path("reports"),
    refresh: bool = False,
    no_llm: bool = False,
    acceptance: bool = False,
    model: str | None = None,
    anonymous: bool = False,
    max_author_checks: int = 150,
    verbose: bool = False,
    settings: Settings | None = None,
    run: Runner | None = None,
    on_start: OnStart | None = None,
    on_done: OnDone | None = None,
) -> BatchResult:
    """Analyse several repositories, continuing when one of them fails."""
    runner = run or run_analysis
    settings = settings or Settings.from_env()
    seen: set[str] = set()
    unique: list[str] = []
    for raw in repos:
        repo = raw.strip() if isinstance(raw, str) else ""
        if repo and repo not in seen:
            seen.add(repo)
            unique.append(repo)

    result = BatchResult()
    total = len(unique)
    for index, repo in enumerate(unique, start=1):
        if on_start is not None:
            on_start(index, total, repo)
        started = time.monotonic()
        item: BatchItem
        try:
            run_result = runner(
                repo,
                window_days=window_days,
                out_dir=Path(out_dir),
                refresh=refresh,
                max_author_checks=max_author_checks,
                anonymous=anonymous,
                verbose=verbose,
                no_llm=no_llm,
                acceptance=acceptance,
                model=model,
                settings=settings,
            )
        except Exception as exc:  # noqa: BLE001 - one bad repo must not stop a batch
            message = str(exc).strip() or type(exc).__name__
            item = BatchItem(
                repo=repo,
                error=message,
                elapsed_seconds=time.monotonic() - started,
            )
        else:
            item = BatchItem(
                repo=repo,
                result=run_result,
                elapsed_seconds=float(
                    getattr(run_result, "elapsed_seconds", 0.0) or 0.0
                ),
            )
        result.items.append(item)
        if on_done is not None:
            on_done(index, total, item)
    return result
