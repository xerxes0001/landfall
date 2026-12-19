from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx

from landfall.github.models import PullRequest, SearchPage

FIXTURES = Path(__file__).parent / "fixtures"


class FakeChatModel:
    model = "fake-model"

    def __init__(self, responses: list[str] | None = None, *, error=None) -> None:
        self.responses = list(responses or [])
        self.error = error
        self.calls: list[dict] = []

    def chat(self, *, messages, schema) -> str:
        self.calls.append(
            {"messages": copy.deepcopy(messages), "schema": copy.deepcopy(schema)}
        )
        if self.error is not None:
            raise self.error
        if not self.responses:
            raise AssertionError("fake model has no scripted response")
        index = min(len(self.calls) - 1, len(self.responses) - 1)
        response = self.responses[index]
        if isinstance(response, BaseException):
            raise response
        return response


def load_tree(name: str) -> dict:
    return json.loads(
        (FIXTURES / name / "tree.json").read_text(encoding="utf-8")
    )


def load_fixture_files(name: str) -> dict[str, str]:
    base = FIXTURES / name / "files"
    return {
        path.relative_to(base).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(base.rglob("*"))
        if path.is_file()
    }


def make_ai_response(
    *,
    stance: str = "conditional",
    confidence: float = 0.8,
    quotes: list[dict] | None = None,
    conditions: list[str] | None = None,
    one_line: str = "AI use is permitted only under the stated conditions.",
) -> str:
    payload = {
        "stance": stance,
        "confidence": confidence,
        "quotes": quotes if quotes is not None else [],
        "conditions": conditions if conditions is not None else [],
        "one_line": one_line,
    }
    return json.dumps(payload)


def make_gate_response(
    *,
    gate: str = "none",
    confidence: float = 0.85,
    quotes: list[dict] | None = None,
    how_to_claim: str = "Open a pull request whenever you are ready.",
    claimed_examples: list[int] | None = None,
) -> str:
    payload = {
        "gate": gate,
        "confidence": confidence,
        "quotes": quotes if quotes is not None else [],
        "how_to_claim": how_to_claim,
        "claimed_examples": claimed_examples if claimed_examples is not None else [],
    }
    return json.dumps(payload)


def make_issue(
    number: int,
    title: str = "Issue",
    *,
    body: str = "",
    assignees: list[str] | None = None,
    comments: int = 0,
    is_pr: bool = False,
) -> dict:
    payload = {
        "number": number,
        "title": title,
        "body": body,
        "comments": comments,
        "assignees": [
            {"login": login} for login in (assignees or [])
        ],
    }
    if is_pr:
        payload["pull_request"] = {
            "url": f"https://api.github.com/repos/o/r/pulls/{number}"
        }
    return payload


class FixtureServer:
    def __init__(
        self,
        fixture: str,
        repo: str,
        *,
        issues: list[dict] | None = None,
    ) -> None:
        self.fixture = fixture
        self.repo = repo
        self.counts = {
            "repo": 0,
            "search": 0,
            "graphql": 0,
            "tree": 0,
            "raw": 0,
            "issues": 0,
        }
        self.tree = load_tree(fixture)
        self.files = load_fixture_files(fixture)
        entries = {
            entry["path"]: entry
            for entry in self.tree["tree"]
            if entry["type"] == "blob"
        }
        self.raw_lookup = {
            (entries[path]["sha"], path): content
            for path, content in self.files.items()
        }
        self.issues = list(issues or [])
        self.tree_etag = f'"{fixture}-tree-v1"'
        self.repo_etag = f'"{fixture}-repo-v1"'
        self.issues_etag = f'"{fixture}-issues-v1"'
        self.merged_at = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
        self.created_at = datetime(2026, 9, 29, 12, 0, tzinfo=timezone.utc)

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "raw.githubusercontent.com":
            self.counts["raw"] += 1
            prefix = f"/{self.repo}/"
            assert request.url.path.startswith(prefix)
            rest = request.url.path[len(prefix):]
            sha, path = rest.split("/", 1)
            content = self.raw_lookup.get((sha, path))
            if content is None:
                return httpx.Response(404, text="not found")
            return httpx.Response(200, text=content)

        path = request.url.path
        if path == f"/repos/{self.repo}":
            self.counts["repo"] += 1
            if request.headers.get("If-None-Match") == self.repo_etag:
                return httpx.Response(304)
            return httpx.Response(
                200,
                headers={"ETag": self.repo_etag},
                json={
                    "id": 42,
                    "full_name": self.repo,
                    "stargazers_count": 30000,
                    "default_branch": "main",
                    "archived": False,
                    "disabled": False,
                    "forks_count": 100,
                    "open_issues_count": 50,
                },
            )
        if path == "/search/issues":
            self.counts["search"] += 1
            items = [
                make_search_item(
                    1, "alice", self.merged_at, created_at=self.created_at
                ),
                make_search_item(
                    2, "bob", self.merged_at, created_at=self.created_at
                ),
            ]
            return httpx.Response(
                200,
                json={
                    "total_count": 2,
                    "items": items,
                    "incomplete_results": False,
                },
            )
        if path == "/graphql":
            self.counts["graphql"] += 1
            body = json.loads(request.content)
            aliases = re.findall(r"(a\d+): search", body["query"])
            return httpx.Response(
                200,
                json={"data": {alias: {"issueCount": 0} for alias in aliases}},
            )
        if path == f"/repos/{self.repo}/git/trees/main":
            self.counts["tree"] += 1
            if request.headers.get("If-None-Match") == self.tree_etag:
                return httpx.Response(304)
            return httpx.Response(
                200,
                headers={"ETag": self.tree_etag},
                json=self.tree,
            )
        if path == f"/repos/{self.repo}/issues":
            self.counts["issues"] += 1
            assert request.url.params.get("state") == "open"
            assert request.url.params.get("per_page") == "20"
            if request.headers.get("If-None-Match") == self.issues_etag:
                return httpx.Response(304)
            return httpx.Response(
                200,
                headers={"ETag": self.issues_etag},
                json=self.issues,
            )
        raise AssertionError(f"unexpected request {request.method} {request.url}")


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self._now = start
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self._now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self._now += seconds

    def advance(self, seconds: float) -> None:
        self._now += seconds


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def make_search_item(
    number: int,
    login: str | None,
    merged_at: datetime,
    *,
    created_at: datetime | None = None,
    association: str = "CONTRIBUTOR",
    user_type: str = "User",
    title: str | None = None,
) -> dict:
    created_at = created_at or merged_at
    user = None if login is None else {"login": login, "type": user_type, "id": number}
    return {
        "number": number,
        "title": title or f"PR {number}",
        "user": user,
        "author_association": association,
        "created_at": iso(created_at),
        "html_url": f"https://github.com/o/r/pull/{number}",
        "pull_request": {"merged_at": iso(merged_at)},
    }


def search_page(items: list[dict], total_count: int | None = None) -> SearchPage:
    parsed = [pr for item in items if (pr := PullRequest.from_search_item(item)) is not None]
    return SearchPage(
        total_count=len(parsed) if total_count is None else total_count,
        items=parsed,
    )
