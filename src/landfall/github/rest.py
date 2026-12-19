from __future__ import annotations

from datetime import date
from urllib.parse import quote

from landfall.github.client import GitHubClient, GitHubError
from landfall.github.models import IssueSample, PullRequest, RepoMeta, RepoTree, SearchPage
from landfall.store.cache import Cache


def get_repo(client: GitHubClient, repo: str) -> RepoMeta:
    payload = client.get(f"/repos/{repo}", etag_ttl=6 * 3600)
    return RepoMeta.model_validate(payload)


def get_tree(client: GitHubClient, repo: str, branch: str) -> RepoTree:
    payload = client.get(
        f"/repos/{repo}/git/trees/{quote(branch, safe='')}",
        params={"recursive": "1"},
    )
    return RepoTree.model_validate(payload)


def search_merged_prs_page(
    client: GitHubClient,
    repo: str,
    start: date,
    page: int = 1,
    per_page: int = 100,
    *,
    cache: Cache | None = None,
) -> SearchPage:
    if cache is not None:
        cached = cache.get_search(repo, start, page)
        if cached is not None:
            items = [
                PullRequest.model_validate(raw) for raw in cached.get("items", [])
            ]
            return SearchPage(
                total_count=int(cached.get("total_count", 0)),
                items=items,
                incomplete_results=bool(cached.get("incomplete_results", False)),
            )

    query = f"repo:{repo} is:pr is:merged merged:>={start.isoformat()}"
    payload = client.get_search(query, page=page, per_page=per_page)
    items = []
    for raw in payload.get("items", []):
        parsed = PullRequest.from_search_item(raw)
        if parsed is not None:
            items.append(parsed)

    result = SearchPage(
        total_count=int(payload.get("total_count", 0)),
        items=items,
        incomplete_results=bool(payload.get("incomplete_results", False)),
    )

    if cache is not None:
        cache.set_search(
            repo,
            start,
            page,
            total_count=result.total_count,
            items=[item.model_dump(mode="json") for item in result.items],
            incomplete_results=result.incomplete_results,
        )

    return result


def get_recent_issues(
    client: GitHubClient,
    repo: str,
    *,
    limit: int = 10,
    per_page: int = 20,
) -> list[IssueSample]:
    payload = client.get(
        f"/repos/{repo}/issues",
        params={"state": "open", "per_page": per_page},
        etag_ttl=0.0,
    )
    if not isinstance(payload, list):
        raise GitHubError(f"unexpected issues payload for {repo}")
    samples: list[IssueSample] = []
    for raw in payload:
        if not isinstance(raw, dict):
            continue
        if "pull_request" in raw:
            continue
        try:
            sample = IssueSample.from_rest(raw)
        except (KeyError, TypeError, ValueError):
            continue
        samples.append(sample)
        if len(samples) >= limit:
            break
    return samples


fetch_recent_issues = get_recent_issues
