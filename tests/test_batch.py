from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from landfall.batch import BatchItem, BatchResult, run_batch
from landfall.config import Settings


def _result(
    document: object = "doc",
    *,
    exit_code: int = 0,
    json_path: str | Path = "reports/o__r.json",
    elapsed: float = 1.25,
) -> SimpleNamespace:
    return SimpleNamespace(
        document=document,
        exit_code=exit_code,
        json_path=Path(json_path),
        elapsed_seconds=elapsed,
    )


class Recorder:
    def __init__(self, outcomes: dict[str, object]) -> None:
        self.outcomes = outcomes
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, repo: str, **kwargs):
        self.calls.append((repo, kwargs))
        outcome = self.outcomes[repo]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def test_run_batch_continues_past_failures_and_passes_options(tmp_path):
    settings = Settings(github_token="tok", ollama_url="http://ollama", model="m")
    outcomes: dict[str, object] = {
        "o/a": _result("doc-a"),
        "o/b": _result("doc-b", exit_code=2),
        "o/c": RuntimeError("boom"),
    }
    runner = Recorder(outcomes)
    events: list[tuple] = []

    result = run_batch(
        ["o/a", " o/b ", "o/a", "", "o/c", "o/b"],
        window_days=30,
        out_dir=tmp_path / "out",
        refresh=True,
        no_llm=True,
        acceptance=True,
        model="m2",
        anonymous=True,
        max_author_checks=7,
        verbose=True,
        settings=settings,
        run=runner,
        on_start=lambda i, t, r: events.append(("start", i, t, r)),
        on_done=lambda i, t, item: events.append(
            ("done", i, t, item.repo, item.status)
        ),
    )

    assert [repo for repo, _ in runner.calls] == ["o/a", "o/b", "o/c"]
    assert [item.status for item in result.items] == ["ok", "degraded", "error"]
    assert result.complete == 1
    assert result.degraded == 1
    assert result.failed == 1
    assert result.exit_code == 1

    degraded = result.items[1]
    assert degraded.repo == "o/b"
    assert degraded.document == "doc-b"
    assert degraded.exit_code == 2
    assert degraded.json_path == Path("reports/o__r.json")
    assert degraded.elapsed_seconds == 1.25
    assert degraded.error is None

    failed = result.items[2]
    assert failed.repo == "o/c"
    assert failed.error == "boom"
    assert failed.result is None
    assert failed.exit_code == 1
    assert failed.document is None
    assert failed.json_path is None
    assert failed.elapsed_seconds >= 0

    assert events == [
        ("start", 1, 3, "o/a"),
        ("done", 1, 3, "o/a", "ok"),
        ("start", 2, 3, "o/b"),
        ("done", 2, 3, "o/b", "degraded"),
        ("start", 3, 3, "o/c"),
        ("done", 3, 3, "o/c", "error"),
    ]

    _, kwargs = runner.calls[0]
    assert kwargs == {
        "window_days": 30,
        "out_dir": Path(tmp_path / "out"),
        "refresh": True,
        "max_author_checks": 7,
        "anonymous": True,
        "verbose": True,
        "no_llm": True,
        "acceptance": True,
        "model": "m2",
        "settings": settings,
    }


@pytest.mark.parametrize(
    ("codes", "expected"),
    [
        ([0, 0], 0),
        ([0, 2], 2),
        ([2, 2], 2),
    ],
)
def test_batch_exit_code_degrades_to_2(tmp_path, codes, expected):
    iterator = iter(codes)
    repos = [f"o/r{i}" for i in range(len(codes))]
    result = run_batch(
        repos,
        out_dir=tmp_path,
        settings=Settings(),
        run=lambda repo, **kwargs: _result(exit_code=next(iterator)),
    )
    assert len(result.items) == len(codes)
    assert result.exit_code == expected


@pytest.mark.parametrize("failed_first", [True, False])
def test_batch_failure_beats_degraded(tmp_path, failed_first):
    outcomes: dict[str, object] = {
        "o/degraded": _result(exit_code=2),
        "o/failed": RuntimeError("boom"),
    }
    repos = (
        ["o/failed", "o/degraded"] if failed_first else ["o/degraded", "o/failed"]
    )
    result = run_batch(
        repos, out_dir=tmp_path, settings=Settings(), run=Recorder(outcomes)
    )
    assert result.degraded == 1
    assert result.failed == 1
    assert result.exit_code == 1


def test_run_batch_with_no_repositories_is_clean(tmp_path):
    result = run_batch([], out_dir=tmp_path, settings=Settings(), run=Recorder({}))
    assert result.items == []
    assert result.complete == 0
    assert result.degraded == 0
    assert result.failed == 0
    assert result.exit_code == 0


def test_batch_item_defaults_and_missing_attributes():
    missing = BatchItem(repo="o/r", error="nope")
    assert missing.status == "error"
    assert missing.exit_code == 1
    assert missing.document is None
    assert missing.json_path is None

    ok = BatchItem(
        repo="o/r", result=SimpleNamespace(exit_code=0), elapsed_seconds=0.4
    )
    assert ok.status == "ok"
    assert ok.exit_code == 0
    assert ok.document is None
    assert ok.json_path is None

    default_exit = BatchItem(repo="o/r", result=SimpleNamespace())
    assert default_exit.status == "ok"
    assert default_exit.exit_code == 0


def test_batch_result_empty_defaults():
    result = BatchResult()
    assert result.items == []
    assert result.complete == result.degraded == result.failed == 0
    assert result.exit_code == 0


def test_run_batch_error_message_falls_back_to_exception_type(tmp_path):
    def runner(repo, **kwargs):
        raise RuntimeError()

    result = run_batch(
        ["o/r"], out_dir=tmp_path, settings=Settings(), run=runner
    )
    assert result.items[0].error == "RuntimeError"
