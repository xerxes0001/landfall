from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from landfall.analysis.newcomers import analyse_newcomers
from landfall.github.graphql import AuthorCheck
from tests.helpers import make_search_item, search_page

END = date(2026, 12, 18)
START90 = date(2026, 9, 19)
START45 = date(2026, 11, 3)
START22 = date(2026, 11, 26)
START11 = date(2026, 12, 7)

MERGED = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
CREATED = datetime(2026, 9, 29, 12, 0, tzinfo=timezone.utc)


class FakeSearch:
    def __init__(self, pages):
        self.pages = pages
        self.calls: list[tuple[date, int]] = []

    def __call__(self, start: date, page: int):
        self.calls.append((start, page))
        return self.pages[(start, page)]


class FakeHistory:
    def __init__(self, established=()):
        self.established = set(established)
        self.calls: list[tuple[list[str], date]] = []

    def __call__(self, logins: list[str], before: date):
        self.calls.append((list(logins), before))
        return {
            login: AuthorCheck(login in self.established, "graphql")
            for login in logins
        }


def run(items, *, established=(), total_count=None, history=None):
    page = search_page(items, total_count=total_count)
    search = FakeSearch({(START90, 1): page})
    history = history or FakeHistory(established)
    result = analyse_newcomers(
        repo="o/r",
        end_date=END,
        requested_days=90,
        search=search,
        history=history,
    )
    return result, search, history


def test_author_with_a_merge_400_days_ago_is_established():
    result, _, history = run(
        [make_search_item(1, "alice", MERGED, created_at=CREATED)],
        established={"alice"},
    )

    assert result.newcomer_landings == 0
    assert result.total_merged_prs == 1
    assert result.distinct_authors == 1
    assert result.authors_checked == 1
    assert history.calls[0][1] == START90


def test_author_with_only_in_window_merges_counts_once_even_with_three_prs():
    items = [
        make_search_item(1, "alice", MERGED, created_at=CREATED),
        make_search_item(2, "alice", MERGED, created_at=CREATED),
        make_search_item(3, "alice", MERGED, created_at=CREATED),
    ]
    result, _, _ = run(items, established=set())

    assert result.newcomer_landings == 1
    assert result.total_merged_prs == 3
    assert result.newcomer_share == pytest.approx(1 / 3)
    assert result.latency.sample_size == 3


def test_first_merge_on_the_windows_first_day_is_a_newcomer():
    merged = datetime(2026, 9, 19, 0, 30, tzinfo=timezone.utc)
    result, _, history = run(
        [make_search_item(1, "alice", merged, created_at=merged)],
        established=set(),
    )

    assert result.newcomer_landings == 1
    assert history.calls[0][1] == START90


def test_author_whose_last_merge_is_the_day_before_window_start_is_established():
    merged = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
    result, _, history = run(
        [make_search_item(1, "alice", merged, created_at=merged)],
        established={"alice"},
    )

    assert result.newcomer_landings == 0
    assert history.calls[0][1] == START90


def test_member_is_excluded_from_the_check_entirely_and_never_queried():
    result, _, history = run(
        [
            make_search_item(
                1,
                "maintainer",
                MERGED,
                created_at=CREATED,
                association="MEMBER",
            )
        ],
        established=set(),
    )

    assert result.newcomer_landings == 0
    assert result.total_merged_prs == 1
    assert result.distinct_authors == 1
    assert result.authors_checked == 0
    assert history.calls == []


def test_bot_type_and_bot_suffix_logins_are_excluded_from_both_sides():
    items = [
        make_search_item(1, "dependabot[bot]", MERGED, created_at=CREATED, user_type="Bot"),
        make_search_item(2, "renovate", MERGED, created_at=CREATED),
        make_search_item(3, "alice", MERGED, created_at=CREATED),
    ]
    result, _, _ = run(items, established=set())

    assert result.total_merged_prs == 1
    assert result.bot_prs_excluded == 2
    assert result.newcomer_landings == 1
    assert result.newcomer_share == 1.0


def test_null_user_stays_in_denominator_but_not_numerator_and_counts_as_ghost():
    items = [
        make_search_item(1, None, MERGED, created_at=CREATED),
        make_search_item(2, "alice", MERGED, created_at=CREATED),
    ]
    result, _, _ = run(items, established=set())

    assert result.total_merged_prs == 2
    assert result.newcomer_landings == 1
    assert result.ghost_authors == 1
    assert result.distinct_authors == 1


def test_bot_inflation_fixture_has_exact_expected_numbers():
    items = [
        make_search_item(i, f"bot{i}[bot]", MERGED, created_at=CREATED, user_type="Bot")
        for i in range(1, 7)
    ]
    items += [
        make_search_item(10, "alice", MERGED, created_at=CREATED),
        make_search_item(11, "bob", MERGED, created_at=CREATED),
        make_search_item(12, "carol", MERGED, created_at=CREATED),
        make_search_item(13, "dave", MERGED, created_at=CREATED),
    ]
    result, _, _ = run(items, established={"carol", "dave"})

    assert result.bot_prs_excluded == 6
    assert result.total_merged_prs == 4
    assert result.newcomer_landings == 2
    assert result.newcomer_share == 0.5


def test_truncation_shrinks_90_day_window_to_45_days():
    first = search_page([], total_count=4000)
    second = search_page(
        [make_search_item(1, "alice", MERGED, created_at=CREATED)],
        total_count=100,
    )
    search = FakeSearch({(START90, 1): first, (START45, 1): second})
    history = FakeHistory(set())

    result = analyse_newcomers(
        repo="o/r",
        end_date=END,
        requested_days=90,
        search=search,
        history=history,
    )

    assert [call[0] for call in search.calls] == [START90, START45]
    assert result.window.requested_days == 90
    assert result.window.effective_days == 45
    assert result.window.truncated is True
    assert result.total_merged_prs == 1
    assert result.newcomer_landings == 1


def test_author_checks_are_capped_most_recent_first_and_marked_estimate():
    items = [
        make_search_item(
            1, "old", datetime(2026, 9, 25, 12, 0, tzinfo=timezone.utc),
            created_at=datetime(2026, 9, 24, 12, 0, tzinfo=timezone.utc),
        ),
        make_search_item(
            2, "mid", datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc),
            created_at=datetime(2026, 10, 14, 12, 0, tzinfo=timezone.utc),
        ),
        make_search_item(
            3, "new", datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
            created_at=datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc),
        ),
    ]
    history = FakeHistory(set())
    search = FakeSearch({(START90, 1): search_page(items)})

    result = analyse_newcomers(
        repo="o/r",
        end_date=END,
        requested_days=90,
        search=search,
        history=history,
        max_author_checks=2,
    )

    assert history.calls[0][0] == ["new", "mid"]
    assert result.authors_checked == 2
    assert result.distinct_authors == 3
    assert result.is_estimate is True
    assert result.newcomer_landings == 2


def test_newcomer_share_can_never_exceed_one_and_landings_never_exceed_authors():
    items = [
        make_search_item(1, "alice", MERGED, created_at=CREATED),
        make_search_item(2, "bob", MERGED, created_at=CREATED),
    ]
    result, _, _ = run(items, established=set())

    assert result.newcomer_landings <= result.distinct_authors
    assert result.newcomer_share <= 1.0


def test_clean_complete_fetch_is_not_estimate():
    result, _, _ = run(
        [
            make_search_item(1, "alice", MERGED, created_at=CREATED),
            make_search_item(2, "bob", MERGED, created_at=CREATED),
        ],
        established=set(),
    )

    assert result.total_merged_prs == 2
    assert result.is_estimate is False


def test_incomplete_results_on_first_used_page_marks_estimate():
    page = search_page(
        [
            make_search_item(1, "alice", MERGED, created_at=CREATED),
            make_search_item(2, "bob", MERGED, created_at=CREATED),
        ],
        total_count=2,
    )
    page.incomplete_results = True
    search = FakeSearch({(START90, 1): page})

    result = analyse_newcomers(
        repo="o/r",
        end_date=END,
        requested_days=90,
        search=search,
        history=FakeHistory(set()),
    )

    assert result.total_merged_prs == 2
    assert result.is_estimate is True


def test_incomplete_results_on_later_used_page_marks_estimate():
    first_items = [
        make_search_item(i, "alice", MERGED, created_at=CREATED)
        for i in range(1, 101)
    ]
    first = search_page(first_items, total_count=101)
    second = search_page(
        [make_search_item(101, "bob", MERGED, created_at=CREATED)],
        total_count=101,
    )
    second.incomplete_results = True
    search = FakeSearch({(START90, 1): first, (START90, 2): second})

    result = analyse_newcomers(
        repo="o/r",
        end_date=END,
        requested_days=90,
        search=search,
        history=FakeHistory(set()),
    )

    assert search.calls == [(START90, 1), (START90, 2)]
    assert result.total_merged_prs == 101
    assert result.is_estimate is True


def test_duplicate_prs_leaving_fewer_unique_than_total_count_marks_estimate():
    result, _, _ = run(
        [
            make_search_item(1, "alice", MERGED, created_at=CREATED),
            make_search_item(1, "alice", MERGED, created_at=CREATED),
            make_search_item(2, "bob", MERGED, created_at=CREATED),
        ],
        total_count=3,
        established=set(),
    )

    assert result.total_merged_prs == 2
    assert result.is_estimate is True


def test_dropped_prs_leaving_fewer_unique_than_total_count_marks_estimate():
    result, _, _ = run(
        [
            make_search_item(1, "alice", MERGED, created_at=CREATED),
            make_search_item(2, "bob", MERGED, created_at=CREATED),
        ],
        total_count=3,
        established=set(),
    )

    assert result.total_merged_prs == 2
    assert result.is_estimate is True


def test_clean_retry_is_not_contaminated_by_discarded_incomplete_page():
    discarded = search_page([], total_count=4000)
    discarded.incomplete_results = True
    clean = search_page(
        [make_search_item(1, "alice", MERGED, created_at=CREATED)],
        total_count=1,
    )
    search = FakeSearch({(START90, 1): discarded, (START45, 1): clean})

    result = analyse_newcomers(
        repo="o/r",
        end_date=END,
        requested_days=90,
        search=search,
        history=FakeHistory(set()),
    )

    assert [call[0] for call in search.calls] == [START90, START45]
    assert result.window.effective_days == 45
    assert result.window.truncated is True
    assert result.total_merged_prs == 1
    assert result.newcomer_landings == 1
    assert result.is_estimate is False


def test_remaining_over_cap_after_shrinking_marks_estimate():
    pages = {
        (START90, 1): search_page([], total_count=4000),
        (START45, 1): search_page([], total_count=4000),
        (START22, 1): search_page([], total_count=4000),
    }
    for page_number in range(1, 11):
        items = [
            make_search_item(number, "alice", MERGED, created_at=CREATED)
            for number in range((page_number - 1) * 100 + 1, page_number * 100 + 1)
        ]
        pages[(START11, page_number)] = search_page(items, total_count=1001)
    search = FakeSearch(pages)

    result = analyse_newcomers(
        repo="o/r",
        end_date=END,
        requested_days=90,
        search=search,
        history=FakeHistory(set()),
    )

    assert [call[0] for call in search.calls[:4]] == [
        START90,
        START45,
        START22,
        START11,
    ]
    assert result.window.effective_days == 11
    assert result.window.truncated is True
    assert result.total_merged_prs == 1000
    assert result.is_estimate is True
