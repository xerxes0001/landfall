from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import httpx
import pytest

from landfall.github.graphql import author_has_merge_before

FIXTURE = Path(__file__).parent / "fixtures" / "handchecked.json"

ALIAS_RE = re.compile(
    r'a(\d+): search\(query: "([^"]*)", type: ISSUE, first: 1\) \{ issueCount \}'
)
AUTHOR_RE = re.compile(r"author:([A-Za-z0-9-]+)")


def test_handchecked_authors_match_recorded_github_history(client_factory):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    if not data.get("recorded"):
        pytest.skip("handchecked.json has not been recorded against the live API")

    cases = {case["author"]: case for case in data["cases"]}
    before = date.fromisoformat(data["window_start"])

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        nodes = {}
        for alias, query in ALIAS_RE.findall(payload["query"]):
            author = AUTHOR_RE.search(query).group(1)
            case = cases[author]
            assert query == case["query"]
            nodes[f"a{alias}"] = {"issueCount": case["issue_count"]}
        return httpx.Response(200, json={"data": nodes})

    client = client_factory(transport=httpx.MockTransport(handler))

    result = author_has_merge_before(client, data["repo"], list(cases), before)

    for author, case in cases.items():
        assert result[author].had_prior is case["expected_had_prior"]
        assert result[author].method == "graphql"
