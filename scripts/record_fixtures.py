"""Record live GitHub API payloads as test fixtures.

Only runs when LANDFALL_RECORD=1 is set. This is a manual step, never part of
the test suite.

    $env:LANDFALL_RECORD = "1"
    python scripts/record_fixtures.py excalidraw/excalidraw --scenario high_stars_low_landings
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from landfall.analysis.newcomers import BOT_LOGINS, PRIVILEGED_ASSOCIATIONS
from landfall.analysis.window import resolve_window
from landfall.config import Settings
from landfall.github import graphql
from landfall.github.client import GitHubClient


def main(argv: list[str] | None = None) -> int:
    if os.environ.get("LANDFALL_RECORD") != "1":
        print(
            "Refusing to hit the live API. Set LANDFALL_RECORD=1 to record fixtures.",
            file=sys.stderr,
        )
        return 1

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", help="Repository as owner/name.")
    parser.add_argument("--scenario", required=True, help="Fixture directory name.")
    parser.add_argument("--window", type=int, default=90, help="Window in days.")
    parser.add_argument(
        "--out", type=Path, default=Path("tests/fixtures"), help="Fixtures root."
    )
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    if not settings.github_token:
        print("GITHUB_TOKEN is required to record fixtures.", file=sys.stderr)
        return 1

    window = resolve_window(args.window)
    target = args.out / args.scenario
    target.mkdir(parents=True, exist_ok=True)

    with GitHubClient(settings.github_token) as client:
        meta_raw = client.get(f"/repos/{args.repo}")
        _write(target / "repo.json", meta_raw)

        query = (
            f"repo:{args.repo} is:pr is:merged "
            f"merged:>={window.start.isoformat()}"
        )
        first_raw = client.get_search(query, page=1, per_page=100)
        total_count = int(first_raw.get("total_count", 0))
        pages = [
            {
                "total_count": total_count,
                "incomplete_results": bool(first_raw.get("incomplete_results")),
                "items": first_raw.get("items", []),
            }
        ]
        page_count = min((total_count + 99) // 100, 10)
        for page in range(2, page_count + 1):
            raw = client.get_search(query, page=page, per_page=100)
            pages.append(
                {
                    "total_count": total_count,
                    "incomplete_results": bool(raw.get("incomplete_results")),
                    "items": raw.get("items", []),
                }
            )

        _write(
            target / "search.json",
            {
                "repo": args.repo,
                "window": {
                    "requested_days": window.requested_days,
                    "start": window.start.isoformat(),
                    "end": window.end.isoformat(),
                },
                "total_count": total_count,
                "pages": pages,
            },
        )

        logins: list[str] = []
        for page in pages:
            for item in page["items"]:
                user = item.get("user")
                if not user:
                    continue
                if item.get("author_association") in PRIVILEGED_ASSOCIATIONS:
                    continue
                login = user["login"]
                if user.get("type") == "Bot" or login.endswith("[bot]"):
                    continue
                if login.lower() in BOT_LOGINS:
                    continue
                if login not in logins:
                    logins.append(login)

        checks = graphql.author_has_merge_before(
            client, args.repo, logins, window.start
        )
        _write(
            target / "authors.json",
            {
                "before": window.start.isoformat(),
                "checks": {
                    login: {
                        "had_prior": check.had_prior,
                        "method": check.method,
                    }
                    for login, check in checks.items()
                },
            },
        )

    print(
        f"recorded {args.repo} into {target} "
        f"({total_count} merged PRs, {len(logins)} authors) at "
        f"{datetime.now(timezone.utc).isoformat()}"
    )
    return 0


def _write(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
