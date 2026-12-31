from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable

from landfall.analysis.latency import LatencyStats, compute_latency
from landfall.analysis.window import Window
from landfall.github.graphql import AuthorCheck
from landfall.github.models import PullRequest, SearchPage

PRIVILEGED_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}

BOT_LOGIN_SUFFIX = "[bot]"
BOT_LOGINS = {
    "dependabot",
    "dependabot-preview",
    "renovate",
    "renovate-bot",
    "github-actions",
    "pre-commit-ci",
    "allcontributors",
    "codecov",
    "mergify",
    "sourcery-ai",
    "coderabbitai",
    "copilot",
    "copilot-swe-agent",
    "vercel",
    "netlify",
    "deepsource-autofix",
    "imgbot",
    "greenkeeper",
    "snyk-bot",
    "whitesource-bolt",
    "restyled-io",
    "stepsecurity-app",
}


@dataclass(frozen=True)
class NewcomerResult:
    window: Window
    total_merged_prs: int
    bot_prs_excluded: int
    ghost_authors: int
    distinct_authors: int
    authors_checked: int
    newcomer_landings: int
    newcomer_share: float
    is_estimate: bool
    latency: LatencyStats
    newcomer_prs: list[PullRequest]


def is_bot(pr: PullRequest) -> bool:
    user = pr.user
    if user is None:
        return False
    return (
        user.type == "Bot"
        or user.login.endswith(BOT_LOGIN_SUFFIX)
        or user.login.lower() in BOT_LOGINS
    )


def analyse_newcomers(
    *,
    repo: str,
    end_date: date,
    requested_days: int,
    search: Callable[[date, int], SearchPage],
    history: Callable[[list[str], date], dict[str, AuthorCheck]],
    max_author_checks: int = 150,
) -> NewcomerResult:
    prs, window, fetch_is_estimate = _fetch_merged_prs(
        search, end_date, requested_days
    )

    human_prs: list[PullRequest] = []
    bot_prs_excluded = 0
    ghost_authors = 0
    for pr in prs:
        if is_bot(pr):
            bot_prs_excluded += 1
            continue
        human_prs.append(pr)
        if pr.user is None:
            ghost_authors += 1

    total_merged_prs = len(human_prs)
    latest: dict[str, datetime] = {}
    privileged: set[str] = set()
    for pr in human_prs:
        if pr.user is None:
            continue
        login = pr.user.login
        if login not in latest or pr.merged_at > latest[login]:
            latest[login] = pr.merged_at
        if (pr.author_association or "").upper() in PRIVILEGED_ASSOCIATIONS:
            privileged.add(login)

    distinct_authors = len(latest)
    candidates = sorted(
        (login for login in latest if login not in privileged),
        key=lambda login: latest[login],
        reverse=True,
    )
    checked_logins = candidates[: max(0, max_author_checks)]
    is_estimate = fetch_is_estimate or len(checked_logins) < len(candidates)

    checks: dict[str, AuthorCheck] = {}
    if checked_logins:
        checks = history(checked_logins, window.start)
    for login in checked_logins:
        if login not in checks:
            checks[login] = AuthorCheck(True, "unknown")
            is_estimate = True

    newcomer_logins = {
        login for login in checked_logins if not checks[login].had_prior
    }
    newcomer_landings = len(newcomer_logins)
    newcomer_prs = [
        pr
        for pr in human_prs
        if pr.user is not None and pr.user.login in newcomer_logins
    ]
    latency = compute_latency(newcomer_prs)
    newcomer_share = (
        newcomer_landings / total_merged_prs if total_merged_prs else 0.0
    )

    if newcomer_landings > distinct_authors:
        raise AssertionError(
            "newcomer_landings cannot exceed distinct_authors: "
            f"{newcomer_landings} > {distinct_authors}"
        )
    if not 0.0 <= newcomer_share <= 1.0:
        raise AssertionError(
            f"newcomer_share must be a ratio, got {newcomer_share}"
        )

    return NewcomerResult(
        window=window,
        total_merged_prs=total_merged_prs,
        bot_prs_excluded=bot_prs_excluded,
        ghost_authors=ghost_authors,
        distinct_authors=distinct_authors,
        authors_checked=len(checked_logins),
        newcomer_landings=newcomer_landings,
        newcomer_share=newcomer_share,
        is_estimate=is_estimate,
        latency=latency,
        newcomer_prs=newcomer_prs,
    )


def _fetch_merged_prs(
    search: Callable[[date, int], SearchPage],
    end_date: date,
    requested_days: int,
) -> tuple[list[PullRequest], Window, bool]:
    days = requested_days

    for attempt in range(4):
        start = end_date - timedelta(days=days)
        first = search(start, 1)
        total = int(first.total_count)

        if total <= 1000 or attempt == 3:
            capped_total = min(total, 1000)
            items = list(first.items)
            incomplete_results = first.incomplete_results
            pages = (capped_total + 99) // 100
            for page in range(2, pages + 1):
                used_page = search(start, page)
                incomplete_results |= used_page.incomplete_results
                items.extend(used_page.items)
            items = _dedupe(items)
            window = Window(
                requested_days=requested_days,
                effective_days=days,
                start=start,
                end=end_date,
                truncated=days != requested_days or total > 1000,
            )
            # Compare with the uncapped count so a still oversized window is partial.
            return items, window, incomplete_results or len(items) < total

        days = max(1, days // 2)

    raise AssertionError("unreachable")


def _dedupe(prs: list[PullRequest]) -> list[PullRequest]:
    seen: set[int] = set()
    unique: list[PullRequest] = []
    for pr in prs:
        if pr.number in seen:
            continue
        seen.add(pr.number)
        unique.append(pr)
    return unique
