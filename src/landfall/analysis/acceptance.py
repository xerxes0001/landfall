from __future__ import annotations

from collections import defaultdict
from typing import Literal, Self

from pydantic import (
    AliasPath,
    AwareDatetime,
    BaseModel,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from landfall.analysis.newcomers import PRIVILEGED_ASSOCIATIONS, is_bot
from landfall.analysis.window import Window
from landfall.github import graphql
from landfall.github.client import GitHubClient
from landfall.github.models import GitHubUser
from landfall.store.cache import Cache


class Acceptance(BaseModel):
    merged: int = Field(ge=0)
    closed_unmerged: int = Field(ge=0)
    rate: float | None = Field(ge=0, le=1)
    is_estimate: bool

    @model_validator(mode="after")
    def _validate_denominator(self) -> Self:
        if (self.rate is None) != (self.merged + self.closed_unmerged == 0):
            raise ValueError("rate must be null exactly when there are no eligible PRs")
        return self


class _Decision(BaseModel):
    number: int = Field(strict=True, gt=0)
    state: Literal["closed"] = "closed"
    user: GitHubUser | None
    author_association: str | None = None
    # Required even when null: an absent key isn't evidence of rejection.
    merged_at: AwareDatetime | None = Field(
        validation_alias=AliasPath("pull_request", "merged_at")
    )

    @field_validator("merged_at", mode="before")
    @classmethod
    def _require_timestamp_or_null(cls, value):
        if value is not None and (not isinstance(value, str) or "T" not in value):
            raise ValueError("expected a GitHub timestamp or null")
        return value


def _fetch_decisions(client: GitHubClient, query: str) -> tuple[list[_Decision], bool]:
    decisions: dict[int, _Decision] = {}
    first = client.get_search(query, page=1, per_page=100)
    total = first.get("total_count") if isinstance(first, dict) else None
    if type(total) is not int or total < 0:
        total = None
    partial = total is None or total > 1000
    pages = max(1, (min(total or 0, 1000) + 99) // 100)
    for page in range(1, pages + 1):
        payload = first if page == 1 else client.get_search(query, page=page, per_page=100)
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            partial = True
            continue
        if payload.get("incomplete_results") or payload.get("total_count") != total:
            partial = True
        items = payload["items"]
        if len(items) > 100:
            partial = True
        for item in items[:100]:
            try:
                decision = _Decision.model_validate(item)
            except ValidationError:
                partial = True
                continue
            if decision.number in decisions:
                partial = True
                continue
            decisions[decision.number] = decision
    return list(decisions.values()), partial or len(decisions) != total


def analyse_acceptance(
    *,
    client: GitHubClient,
    repo: str,
    window: Window,
    cache: Cache,
    max_author_checks: int,
) -> Acceptance:
    """Count decisions for authors with no merge before the effective window."""
    query = (
        f"repo:{repo} is:pr is:closed "
        f"closed:{window.start.isoformat()}..{window.end.isoformat()}"
    )
    decisions, partial = _fetch_decisions(client, query)
    by_author: dict[str, list[bool]] = defaultdict(list)
    privileged: set[str] = set()
    for decision in decisions:
        if decision.user is None or is_bot(decision):  # type: ignore[arg-type]
            continue
        login = decision.user.login
        if login.lower() == "ghost":
            continue
        if not graphql.LOGIN_RE.fullmatch(login):
            partial = True
            continue
        if (decision.author_association or "").upper() in PRIVILEGED_ASSOCIATIONS:
            privileged.add(login)
        by_author[login].append(decision.merged_at is not None)

    # Select independently of disposition and of the order of search results.
    candidates = sorted(by_author.keys() - privileged)
    selected = candidates[:max(0, max_author_checks)]
    if len(selected) < len(candidates):
        partial = True
    checks = {}
    if selected:
        checks = graphql.author_has_merge_before(
            client, repo, selected, window.start, cache=cache
        )

    merged = total = 0
    for login in selected:
        check = checks.get(login)
        if check is None or check.method == "unknown" or check.had_prior is None:
            partial = True
            continue
        if not check.had_prior:
            merged += sum(by_author[login])
            total += len(by_author[login])
    return Acceptance(
        merged=merged,
        closed_unmerged=total - merged,
        rate=merged / total if total else None,
        is_estimate=partial,
    )
