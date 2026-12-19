from __future__ import annotations

import json
import re
from datetime import date

import httpx

from landfall.github.client import Pool
from landfall.github.graphql import author_has_merge_before

BEFORE = date(2026, 9, 19)

ALIAS_RE = re.compile(
    r'a(\d+): search\(query: "([^"]*)", type: ISSUE, first: 1\) \{ issueCount \}'
)
AUTHOR_RE = re.compile(r"author:([A-Za-z0-9-]+)")


def parse_queries(request: httpx.Request) -> list[tuple[str, str]]:
    payload = json.loads(request.content)
    return ALIAS_RE.findall(payload["query"])


def respond(
    queries: list[tuple[str, str]], established: set[str] | None = None
) -> httpx.Response:
    established = established or set()
    data = {}
    for alias, query in queries:
        login = AUTHOR_RE.search(query).group(1)
        data[f"a{alias}"] = {"issueCount": 1 if login in established else 0}
    return httpx.Response(200, json={"data": data})


def test_100_logins_produce_5_requests_of_20_aliases(client_factory):
    chunk_sizes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        queries = parse_queries(request)
        chunk_sizes.append(len(queries))
        return respond(queries)

    client = client_factory(transport=httpx.MockTransport(handler))
    logins = [f"user{i}" for i in range(100)]

    result = author_has_merge_before(client, "o/r", logins, BEFORE)

    assert chunk_sizes == [20, 20, 20, 20, 20]
    assert client.calls[Pool.GRAPHQL] == 5
    assert set(result) == set(logins)
    assert all(check.had_prior is False for check in result.values())
    assert all(check.method == "graphql" for check in result.values())


def test_chunk_error_splits_and_final_results_match_unbatched_answers(client_factory):
    chunk_sizes: list[int] = []
    established = {f"user{i}" for i in range(0, 20, 3)}

    def handler(request: httpx.Request) -> httpx.Response:
        queries = parse_queries(request)
        chunk_sizes.append(len(queries))
        if len(queries) > 10:
            return httpx.Response(200, json={"errors": [{"message": "query too complex"}], "data": None})
        return respond(queries, established)

    client = client_factory(transport=httpx.MockTransport(handler))
    logins = [f"user{i}" for i in range(20)]

    result = author_has_merge_before(client, "o/r", logins, BEFORE)

    assert chunk_sizes == [20, 10, 10]
    for login in logins:
        assert result[login].had_prior is (login in established)
        assert result[login].method == "graphql"


def test_login_that_always_fails_falls_back_to_rest_search(client_factory):
    graphql_requests: list[httpx.Request] = []
    rest_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/graphql":
            graphql_requests.append(request)
            return httpx.Response(200, json={"errors": [{"message": "always fails"}]})
        rest_requests.append(request)
        return httpx.Response(200, json={"total_count": 0, "items": [], "incomplete_results": False})

    client = client_factory(transport=httpx.MockTransport(handler))

    result = author_has_merge_before(client, "o/r", ["baduser"], BEFORE)

    assert result["baduser"].had_prior is False
    assert result["baduser"].method == "rest_search"
    assert len(graphql_requests) == 1
    assert len(rest_requests) == 1
    assert "merged:<2026-09-19" in rest_requests[0].url.params["q"]
    assert "is:pr" in rest_requests[0].url.params["q"]


def test_empty_login_list_makes_zero_requests(client_factory):
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request should be made")

    client = client_factory(transport=httpx.MockTransport(handler))

    assert author_has_merge_before(client, "o/r", [], BEFORE) == {}
