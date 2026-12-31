from __future__ import annotations

from datetime import date, datetime, timezone
from unittest.mock import Mock, call

import pytest
from pydantic import ValidationError

from landfall.analysis.acceptance import Acceptance, analyse_acceptance
from landfall.analysis.window import Window
from landfall.github import graphql
from landfall.github.client import GitHubClient
from landfall.github.graphql import AuthorCheck
from tests.helpers import make_search_item

WINDOW = Window(90, 45, date(2026, 10, 1), date(2026, 11, 15), truncated=True)
QUERY = "repo:o/r is:pr is:closed closed:2026-10-01..2026-11-15"
MERGED = datetime(2026, 10, 1, tzinfo=timezone.utc)
NEW = AuthorCheck(False, "graphql")
PRIOR = AuthorCheck(True, "graphql")


def pr(number, login="alice", *, merged=True, **kwargs):
    item = make_search_item(number, login, MERGED, **kwargs)
    if not merged:
        item["pull_request"]["merged_at"] = None
    return item


@pytest.fixture
def client():
    return Mock(spec=GitHubClient)


@pytest.fixture
def history(monkeypatch):
    history = Mock(return_value={"alice": NEW})
    monkeypatch.setattr(graphql, "author_has_merge_before", history)
    return history


def run(client, cache, items, *, limit=150, total=None, incomplete_page=None):
    def search(query, *, page, per_page):
        assert query == QUERY
        assert per_page == 100
        return {
            "total_count": len(items) if total is None else total,
            "incomplete_results": page == incomplete_page,
            "items": items[(page - 1) * 100:page * 100],
        }

    client.get_search.side_effect = search
    return analyse_acceptance(
        client=client, repo="o/r", window=WINDOW, cache=cache, max_author_checks=limit
    )


def test_counts_each_decision_including_authors_who_never_merged(client, cache, history):
    history.return_value = {"alice": NEW, "bob": NEW, "veteran": PRIOR}
    items = [
        pr(1), pr(2), pr(3, merged=False), pr(4, "bob", merged=False),
        pr(5, "veteran"), pr(6, "veteran", merged=False),
        pr(7, "renovate"), pr(8, "ci[bot]"), pr(9, "robot", user_type="Bot"),
        pr(10, None), pr(11, "maintainer"),
        pr(12, "maintainer", association="member", merged=False),
        pr(13, "owner", association="OWNER"),
        pr(14, "staff", association="COLLABORATOR"),
        pr(15, "ghost", merged=False),
    ]
    result = run(client, cache, items)
    assert result == Acceptance(merged=2, closed_unmerged=2, rate=0.5, is_estimate=False)
    history.assert_called_once_with(
        client, "o/r", ["alice", "bob", "veteran"], WINDOW.start, cache=cache
    )


def test_no_eligible_decisions_is_distinct_from_no_merges(client, cache, history):
    empty = run(client, cache, [])
    history.assert_not_called()
    assert empty == Acceptance(merged=0, closed_unmerged=0, rate=None, is_estimate=False)
    assert run(client, cache, [pr(1, merged=False)]).rate == 0.0
    history.return_value = {"alice": PRIOR}
    assert run(client, cache, [pr(1), pr(2, merged=False)]) == empty


@pytest.mark.parametrize("rate", [None, -0.1, 1.1])
def test_rate_requires_a_ratio_for_nonempty_counts(rate):
    with pytest.raises(ValidationError):
        Acceptance(merged=1, closed_unmerged=0, rate=rate, is_estimate=False)


@pytest.mark.parametrize("bad", [
    None, {}, {"pull_request": {}}, {"pull_request": None},
    {"pull_request": {"merged_at": "yesterday"}},
    {"pull_request": {"merged_at": 0}}, {"user": {"login": "bad login"}},
    {"number": True}, {"state": "open"},
])
def test_bad_rows_are_not_rejections(client, cache, history, bad):
    item = pr(2) | bad if bad else bad
    result = run(client, cache, [pr(1), item])
    assert result == Acceptance(merged=1, closed_unmerged=0, rate=1.0, is_estimate=True)


@pytest.mark.parametrize("incomplete_page", [None, 1, 2])
def test_page_completeness(client, cache, history, incomplete_page):
    items = [pr(i) for i in range(1, 101)] + [pr(101, merged=False)]
    result = run(client, cache, items, incomplete_page=incomplete_page)
    assert result.rate == pytest.approx(100 / 101)
    assert result.is_estimate == (incomplete_page is not None)


@pytest.mark.parametrize("items", [[pr(1), pr(1)], [pr(1)]])
def test_duplicate_or_short_search_is_partial(client, cache, history, items):
    result = run(client, cache, items, total=2)
    assert result.merged == 1
    assert result.is_estimate


def test_cap_uses_one_cohort_and_ten_pages(client, cache, history):
    result = run(client, cache, [pr(i) for i in range(1, 1002)])
    assert client.get_search.call_args_list == [
        call(QUERY, page=page, per_page=100) for page in range(1, 11)
    ]
    assert result.merged == 1000
    assert result.is_estimate


def test_author_limit_is_stable_and_keeps_all_selected_prs(client, cache, history):
    items = [pr(1, "zed"), pr(2, merged=False), pr(3, merged=False)]
    for rows in (items, items[::-1]):
        result = run(client, cache, rows, limit=1)
        assert result == Acceptance(merged=0, closed_unmerged=2, rate=0, is_estimate=True)
        assert history.call_args.args[2] == ["alice"]
    history.reset_mock()
    result = run(client, cache, items, limit=0)
    history.assert_not_called()
    assert result.is_estimate and result.rate is None


def test_unresolved_histories_are_excluded_from_both_counts(client, cache, history):
    history.return_value = {"alice": NEW, "bob": AuthorCheck(False, "unknown")}
    result = run(client, cache, [pr(1), pr(2, "bob"), pr(3, "missing", merged=False)])
    assert result == Acceptance(merged=1, closed_unmerged=0, rate=1.0, is_estimate=True)
