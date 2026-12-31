from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date

from landfall.github.client import GitHubClient, GitHubError, RateLimitExhausted
from landfall.store.cache import Cache

CHUNK_SIZE = 20
LOGIN_RE = re.compile(r"^[A-Za-z0-9-]+$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


@dataclass(frozen=True)
class AuthorCheck:
    had_prior: bool
    method: str


def author_has_merge_before(
    client: GitHubClient,
    repo: str,
    logins: list[str],
    before_date: date,
    *,
    cache: Cache | None = None,
) -> dict[str, AuthorCheck]:
    _validate_repo(repo)
    unique: list[str] = list(dict.fromkeys(logins))
    for login in unique:
        if not LOGIN_RE.fullmatch(login):
            raise ValueError(f"invalid GitHub login: {login!r}")

    results: dict[str, AuthorCheck] = {}
    pending: list[str] = []
    for login in unique:
        cached = cache.get_author(repo, login, before_date) if cache else None
        if cached is not None:
            results[login] = AuthorCheck(
                bool(cached["had_prior"]),
                str(cached["method"]),
            )
        else:
            pending.append(login)

    pending_set = set(pending)
    if getattr(client, "anonymous", False):
        for login in pending:
            results.update(_rest_fallback(client, repo, login, before_date))
    else:
        for index in range(0, len(pending), CHUNK_SIZE):
            chunk = pending[index : index + CHUNK_SIZE]
            results.update(_check_chunk(client, repo, chunk, before_date))

    if cache is not None:
        for login in pending_set.intersection(results):
            check = results[login]
            cache.set_author(
                repo,
                login,
                before_date,
                had_prior=check.had_prior,
                method=check.method,
            )

    return {login: results[login] for login in unique if login in results}


def _check_chunk(
    client: GitHubClient,
    repo: str,
    logins: list[str],
    before_date: date,
) -> dict[str, AuthorCheck]:
    if not logins:
        return {}

    query = _build_query(repo, logins, before_date)
    try:
        payload = client.post_graphql(query)
    except RateLimitExhausted:
        raise
    except GitHubError:
        return _split(client, repo, logins, before_date)

    if not isinstance(payload, dict):
        return _split(client, repo, logins, before_date)

    data = payload.get("data")
    errors = payload.get("errors")
    if errors or not isinstance(data, dict):
        return _split(client, repo, logins, before_date)

    checks: dict[str, AuthorCheck] = {}
    for index, login in enumerate(logins):
        node = data.get(f"a{index}")
        if not isinstance(node, dict) or node.get("issueCount") is None:
            return _split(client, repo, logins, before_date)
        checks[login] = AuthorCheck(int(node["issueCount"]) > 0, "graphql")
    return checks


def _split(
    client: GitHubClient,
    repo: str,
    logins: list[str],
    before_date: date,
) -> dict[str, AuthorCheck]:
    if len(logins) == 1:
        return _rest_fallback(client, repo, logins[0], before_date)

    middle = len(logins) // 2
    checks = _check_chunk(client, repo, logins[:middle], before_date)
    checks.update(_check_chunk(client, repo, logins[middle:], before_date))
    return checks


def _rest_fallback(
    client: GitHubClient,
    repo: str,
    login: str,
    before_date: date,
) -> dict[str, AuthorCheck]:
    query = (
        f"repo:{repo} is:pr is:merged author:{login} "
        f"merged:<{before_date.isoformat()}"
    )
    payload = client.get_search(query, page=1, per_page=1)
    # One match proves prior history. A partial search with no matches proves nothing.
    had_prior = int(payload.get("total_count", 0)) > 0
    if not had_prior and payload.get("incomplete_results"):
        return {}
    return {login: AuthorCheck(had_prior, "rest_search")}


def _build_query(repo: str, logins: list[str], before_date: date) -> str:
    lines = []
    for index, login in enumerate(logins):
        search = (
            f"repo:{repo} is:pr is:merged author:{login} "
            f"merged:<{before_date.isoformat()}"
        )
        lines.append(
            f'  a{index}: search(query: {json.dumps(search)}, '
            f"type: ISSUE, first: 1) {{ issueCount }}"
        )
    return "query {\n" + "\n".join(lines) + "\n}"


def _validate_repo(repo: str) -> None:
    if not REPO_RE.fullmatch(repo):
        raise ValueError(f"invalid repository name: {repo!r}; expected owner/repo")
