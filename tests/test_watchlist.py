from __future__ import annotations

import json
from pathlib import Path

import pytest

from landfall.watchlist import (
    DEFAULT_WATCHLIST,
    Watchlist,
    merge_repos,
    read_repo_lines,
    validate_repo,
)


@pytest.mark.parametrize("repo", ["owner/repo", "OWASP/legacy2mcp", "a.b/c-d_e", " x/y "])
def test_validate_repo_accepts_owner_name(repo):
    assert validate_repo(repo) == repo.strip()


@pytest.mark.parametrize(
    "repo",
    [
        "",
        "   ",
        "owner",
        "owner/",
        "/repo",
        "owner/repo/extra",
        "two words/repo",
        "owner/repo?x=1",
        "owner/repo#frag",
        "../etc/passwd",
        "owner /repo",
    ],
)
def test_validate_repo_rejects_anything_but_owner_name(repo):
    with pytest.raises(ValueError):
        validate_repo(repo)


def test_default_watchlist_path():
    assert DEFAULT_WATCHLIST == Path(".landfall/watchlist.json")


def test_new_watchlist_is_empty_and_missing_file_is_not_created(tmp_path):
    path = tmp_path / "nested" / "watchlist.json"
    watchlist = Watchlist(path)
    assert watchlist.list() == []
    assert len(watchlist) == 0
    assert "o/r" not in watchlist
    assert not path.exists()


def test_add_is_deduplicated_persisted_and_stripped(tmp_path):
    path = tmp_path / "watchlist.json"
    watchlist = Watchlist(path)

    assert watchlist.add(" OWASP/legacy2mcp ") is True
    assert watchlist.add("pallets/werkzeug") is True
    assert watchlist.add("OWASP/legacy2mcp") is False

    assert watchlist.list() == ["OWASP/legacy2mcp", "pallets/werkzeug"]
    assert "pallets/werkzeug" in watchlist
    assert len(watchlist) == 2
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "repos": ["OWASP/legacy2mcp", "pallets/werkzeug"]
    }
    assert not path.with_name("watchlist.json.tmp").exists()


def test_add_and_remove_reject_invalid_names_without_changing_list(tmp_path):
    path = tmp_path / "watchlist.json"
    watchlist = Watchlist(path)
    watchlist.add("o/r")

    with pytest.raises(ValueError):
        watchlist.add("not a repo")
    with pytest.raises(ValueError):
        watchlist.remove("also bad")

    assert watchlist.list() == ["o/r"]


def test_remove_returns_false_for_unwatched(tmp_path):
    path = tmp_path / "watchlist.json"
    watchlist = Watchlist(path)
    watchlist.add("o/r")

    assert watchlist.remove("other/repo") is False
    assert watchlist.remove("o/r") is True
    assert watchlist.remove("o/r") is False
    assert watchlist.list() == []
    assert json.loads(path.read_text(encoding="utf-8")) == {"repos": []}


def test_load_existing_dict_skips_duplicates_invalid_and_non_strings(tmp_path):
    path = tmp_path / "watchlist.json"
    path.write_text(
        json.dumps(
            {
                "repos": [
                    " OWASP/legacy2mcp ",
                    "OWASP/legacy2mcp",
                    "bad entry",
                    42,
                    None,
                    "pallets/werkzeug",
                ]
            }
        ),
        encoding="utf-8",
    )
    assert Watchlist(path).list() == ["OWASP/legacy2mcp", "pallets/werkzeug"]


def test_load_accepts_plain_list_and_ignores_wrong_shapes(tmp_path):
    as_list = tmp_path / "as_list.json"
    as_list.write_text(json.dumps(["a/b", "c/d"]), encoding="utf-8")
    assert Watchlist(as_list).list() == ["a/b", "c/d"]

    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps({"repos": "a/b"}), encoding="utf-8")
    assert Watchlist(wrong).list() == []

    obj = tmp_path / "obj.json"
    obj.write_text(json.dumps({"repos": [{"repo": "a/b"}]}), encoding="utf-8")
    assert Watchlist(obj).list() == []


def test_load_ignores_corrupt_or_non_json_files(tmp_path):
    corrupt = tmp_path / "watchlist.json"
    corrupt.write_text("{not json", encoding="utf-8")
    assert Watchlist(corrupt).list() == []

    non_json = tmp_path / "other.json"
    non_json.write_text('"a/b"', encoding="utf-8")
    assert Watchlist(non_json).list() == []


def test_disabled_watchlist_does_not_write_but_still_loads(tmp_path):
    path = tmp_path / "watchlist.json"
    path.write_text(json.dumps({"repos": ["o/r"]}), encoding="utf-8")
    watchlist = Watchlist(path, enabled=False)
    assert watchlist.list() == ["o/r"]
    assert watchlist.add("x/y") is True
    assert watchlist.list() == ["o/r", "x/y"]
    assert json.loads(path.read_text(encoding="utf-8")) == {"repos": ["o/r"]}

    missing = Watchlist(tmp_path / "new.json", enabled=False)
    missing.add("x/y")
    assert not (tmp_path / "new.json").exists()


def test_read_repo_lines_ignores_blanks_and_comments(tmp_path):
    path = tmp_path / "repos.txt"
    path.write_text(
        "# core repos\n"
        "OWASP/legacy2mcp  # our repos\n"
        "\n"
        "   pallets/werkzeug   \n"
        "# trailing comment only\n",
        encoding="utf-8",
    )
    assert read_repo_lines(path) == ["OWASP/legacy2mcp", "pallets/werkzeug"]


def test_read_repo_lines_on_empty_file(tmp_path):
    path = tmp_path / "repos.txt"
    path.write_text("", encoding="utf-8")
    assert read_repo_lines(path) == []


def test_merge_repos_preserves_first_seen_order_and_skips_blanks():
    merged = merge_repos(
        [" a/b ", "", "c/d"],
        ["c/d", "e/f", "   "],
        [],
        ["a/b", "g/h"],
    )
    assert merged == ["a/b", "c/d", "e/f", "g/h"]
