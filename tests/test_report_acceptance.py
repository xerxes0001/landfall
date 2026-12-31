from __future__ import annotations

import json
from datetime import date

import httpx
from typer.testing import CliRunner

from landfall.cli import app
from landfall.config import Settings
from landfall.report import run_analysis
from landfall.store.cache import Cache
from landfall.store.db import Database
from tests.helpers import FixtureServer, make_search_item


def test_closed_pr_outcomes_in_cli_and_saved_report(tmp_path, monkeypatch):
    server = FixtureServer("gate_checkbox", "o/r")
    closed_queries = []

    def handler(request):
        query = request.url.params.get("q", "")
        if "is:closed" not in query:
            return server.handler(request)
        closed_queries.append(query)
        merged = make_search_item(1, "alice", server.merged_at)
        other = make_search_item(3, "charlie", server.merged_at)
        other["pull_request"]["merged_at"] = None
        for item in (merged, other):
            item.update(state="closed", closed_at="2026-10-01T12:00:00Z")
        return httpx.Response(200, json={
            "items": [merged, other], "total_count": 2, "incomplete_results": False,
        })

    def analyse(repo, **kwargs):
        return run_analysis(
            repo, **kwargs, cache=Cache(tmp_path / "cache.json"),
            db=Database(tmp_path / "cache.db"), transport=httpx.MockTransport(handler),
            end_date=date(2026, 12, 18),
        )

    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setattr("landfall.cli.run_analysis", analyse)
    baseline = analyse("o/r", no_llm=True, out_dir=tmp_path)
    assert baseline.document.newcomer_acceptance is None
    assert not closed_queries
    result = CliRunner().invoke(app, [
        "analyse", "o/r", "--acceptance", "--no-llm", "--out", str(tmp_path),
    ])
    assert result.exit_code == 0, result.output
    assert "newcomer acceptance 50.0%" in result.output
    assert "1 merged, 1 closed without merging" in result.output
    assert len(closed_queries) == 1
    assert "closed:2026-09-19..2026-12-18" in closed_queries[0]
    report = json.loads(baseline.json_path.read_text())
    assert report["newcomer_acceptance"] == {
        "merged": 1, "closed_unmerged": 1, "rate": 0.5, "is_estimate": False,
    }
    assert report["score"] == baseline.document.score.model_dump()


def test_closed_search_failure_preserves_core_report(tmp_path):
    server = FixtureServer("gate_checkbox", "o/r")

    def handler(request):
        if "is:closed" in request.url.params.get("q", ""):
            return httpx.Response(422, json={"message": "Search unavailable"})
        return server.handler(request)

    result = run_analysis(
        "o/r", acceptance=True, no_llm=True, out_dir=tmp_path,
        settings=Settings(github_token="test-token"),
        cache=Cache(tmp_path / "cache.json"), db=Database(tmp_path / "cache.db"),
        transport=httpx.MockTransport(handler), end_date=date(2026, 12, 18),
    )
    assert result.exit_code == 2
    assert result.document.degraded_reasons == ["acceptance_unavailable"]
    assert result.document.newcomer_acceptance is None
    assert result.document.newcomers.total_merged_prs == 2
    assert result.json_path.is_file()
