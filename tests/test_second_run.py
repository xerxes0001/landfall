from __future__ import annotations

from datetime import date, datetime, timezone

import httpx

from landfall.cli import _print_summary
from landfall.github.client import GitHubClient, Pool
from landfall.report import run_analysis
from landfall.store.cache import Cache
from landfall.store.db import Database
from tests.helpers import FakeClock, make_search_item

END = date(2026, 12, 18)
MERGED = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
CREATED = datetime(2026, 9, 29, 12, 0, tzinfo=timezone.utc)


def test_second_run_makes_zero_search_and_graphql_calls(tmp_path):
    clock = FakeClock()
    counts = {"repo": 0, "search": 0, "graphql": 0, "tree": 0, "issues": 0}
    repo_payload = {
        "id": 1,
        "full_name": "o/r",
        "stargazers_count": 1234,
        "default_branch": "main",
        "archived": False,
        "disabled": False,
        "forks_count": 10,
        "open_issues_count": 5,
    }
    items = [
        make_search_item(1, "alice", MERGED, created_at=CREATED),
        make_search_item(2, "bob", MERGED, created_at=CREATED),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/o/r":
            counts["repo"] += 1
            if request.headers.get("If-None-Match") == '"repo-v1"':
                return httpx.Response(304)
            return httpx.Response(200, headers={"ETag": '"repo-v1"'}, json=repo_payload)
        if path == "/search/issues":
            counts["search"] += 1
            return httpx.Response(
                200,
                json={"total_count": 2, "items": items, "incomplete_results": False},
            )
        if path == "/graphql":
            counts["graphql"] += 1
            return httpx.Response(
                200,
                json={"data": {"a0": {"issueCount": 0}, "a1": {"issueCount": 0}}},
            )
        if path == "/repos/o/r/git/trees/main":
            counts["tree"] += 1
            if request.headers.get("If-None-Match") == '"tree-v1"':
                return httpx.Response(304)
            return httpx.Response(
                200,
                headers={"ETag": '"tree-v1"'},
                json={"sha": "root", "tree": [], "truncated": False},
            )
        if path == "/repos/o/r/issues":
            counts["issues"] += 1
            if request.headers.get("If-None-Match") == '"issues-v1"':
                return httpx.Response(304)
            return httpx.Response(200, headers={"ETag": '"issues-v1"'}, json=[])
        raise AssertionError(f"unexpected path: {path}")

    cache_path = tmp_path / "cache.json"
    cache1 = Cache(cache_path)
    client1 = GitHubClient(
        "test-token",
        transport=httpx.MockTransport(handler),
        cache=cache1,
        sleep=clock.sleep,
        now=clock.now,
    )

    first = run_analysis(
        "o/r",
        out_dir=tmp_path / "reports",
        client=client1,
        cache=cache1,
        db=Database(tmp_path / "cache.db"),
        no_llm=True,
        end_date=END,
    )

    assert first.json_path.exists()
    assert first.document.newcomers.newcomer_landings == 2
    assert counts == {
        "repo": 1,
        "search": 1,
        "graphql": 1,
        "tree": 1,
        "issues": 1,
    }
    assert first.document.claim_gate is not None
    assert first.document.claim_gate.gate == "none"
    assert first.document.claim_gate.source == "heuristic"

    clock.advance(7 * 3600)
    cache2 = Cache(cache_path)
    client2 = GitHubClient(
        "test-token",
        transport=httpx.MockTransport(handler),
        cache=cache2,
        sleep=clock.sleep,
        now=clock.now,
    )

    second = run_analysis(
        "o/r",
        out_dir=tmp_path / "reports",
        client=client2,
        cache=cache2,
        db=Database(tmp_path / "cache.db"),
        no_llm=True,
        end_date=END,
    )

    assert client2.calls[Pool.CORE] == 0
    assert client2.calls[Pool.SEARCH] == 0
    assert client2.calls[Pool.GRAPHQL] == 0
    assert counts["search"] == 1
    assert counts["graphql"] == 1
    assert counts["repo"] == 2
    assert counts["tree"] == 2
    assert counts["issues"] == 2
    assert second.document.newcomers.newcomer_landings == 2
    assert second.document.ai_policy.source == "prefilter"
    assert second.document.claim_gate == first.document.claim_gate


def test_incomplete_search_and_unconfirmed_author_are_retried(tmp_path, capsys):
    searches = {"prs": 0, "history": 0}
    item = make_search_item(1, "alice", MERGED, created_at=CREATED)

    def handler(request):
        if request.url.path == "/search/issues":
            kind = "history" if "author:" in request.url.params["q"] else "prs"
            searches[kind] += 1
            items = [item] if kind == "prs" else []
            return httpx.Response(200, json={
                "items": items,
                "total_count": len(items),
                "incomplete_results": searches[kind] == 1,
            })
        if request.url.path == "/graphql":
            return httpx.Response(200, json={"errors": [{"message": "retry via REST"}]})
        payload = {
            "/repos/o/r": {"full_name": "o/r", "stargazers_count": 1},
            "/repos/o/r/git/trees/main": {"sha": "root", "tree": []},
            "/repos/o/r/issues": [],
        }[request.url.path]
        return httpx.Response(200, json=payload)

    def analyse():
        cache = Cache(tmp_path / "cache.json")
        with GitHubClient("test-token", transport=httpx.MockTransport(handler), cache=cache) as client:
            return run_analysis(
                "o/r", out_dir=tmp_path, client=client, cache=cache,
                db=Database(tmp_path / "cache.db"), no_llm=True, end_date=END,
            )

    first = analyse()
    assert first.document.newcomers.is_estimate
    assert first.document.newcomers.newcomer_landings == 0
    assert "incomplete" in first.document.score.why
    _print_summary(first)
    assert "(estimate)" in capsys.readouterr().out

    second = analyse()
    assert not second.document.newcomers.is_estimate
    assert second.document.newcomers.newcomer_landings == 1
    assert analyse().document.newcomers == second.document.newcomers
    assert searches == {"prs": 2, "history": 2}
