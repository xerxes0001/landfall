from __future__ import annotations

import json

from landfall.report_store import (
    list_reports,
    load_all_reports,
    read_report,
    read_report_file,
    report_id,
    report_path,
    split_report_id,
    summarise,
)


def _document(
    full_name: str = "o/r",
    *,
    total: int = 80,
    verdict: str = "landable",
    stars: int = 42,
    generated_at: str = "2026-12-25T10:00:00+00:00",
    degraded: bool = False,
) -> dict:
    return {
        "schema_version": 1,
        "tool_version": "0.2.0",
        "generated_at": generated_at,
        "repo": {
            "full_name": full_name,
            "stars": stars,
            "archived": False,
            "default_branch": "main",
        },
        "window": {
            "requested_days": 90,
            "effective_days": 90,
            "start": "2026-09-26T00:00:00+00:00",
            "end": generated_at,
            "truncated": False,
        },
        "newcomers": {
            "total_merged_prs": 20,
            "bot_prs_excluded": 1,
            "ghost_authors": 0,
            "distinct_authors": 5,
            "authors_checked": 5,
            "newcomer_landings": 2,
            "newcomer_share": 0.1,
            "is_estimate": False,
        },
        "score": {
            "total": total,
            "verdict": verdict,
            "confidence": "medium",
            "why": "because",
            "weight_denominator": 100,
        },
        "degraded": degraded,
        "degraded_reasons": ["model_unavailable"] if degraded else [],
    }


def _write(reports_dir, full_name: str, **kwargs):
    document = _document(full_name, **kwargs)
    path = report_path(reports_dir, full_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return document, path


def test_report_path_and_id():
    assert report_id("OWASP/legacy2mcp") == "OWASP__legacy2mcp"
    assert report_path("reports", "OWASP/legacy2mcp").name == "OWASP__legacy2mcp.json"


def test_split_report_id():
    assert split_report_id("o__r") == ("o", "r")
    assert split_report_id("o") is None
    assert split_report_id("o__") is None
    assert split_report_id("__r") is None
    assert split_report_id("a__b__c") is None
    assert split_report_id("") is None


def test_summarise_projects_the_list_fields():
    summary = summarise(_document("o/r", total=77, verdict="worth_a_try", stars=5, degraded=True))
    assert summary == {
        "id": "o__r",
        "full_name": "o/r",
        "stars": 5,
        "generated_at": "2026-12-25T10:00:00+00:00",
        "tool_version": "0.2.0",
        "score": 77,
        "verdict": "worth_a_try",
        "confidence": "medium",
        "degraded": True,
        "degraded_reasons": ["model_unavailable"],
        "window_days": 90,
        "newcomer_landings": 2,
        "total_merged_prs": 20,
    }


def test_read_report_requires_repo_and_score_objects(tmp_path):
    path = tmp_path / "o__r.json"
    path.write_text(json.dumps({"repo": {"full_name": "o/r"}}), encoding="utf-8")
    assert read_report_file(path) is None
    assert read_report(tmp_path, "o/r") is None

    path.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    assert read_report_file(path) is None

    path.write_text("{broken", encoding="utf-8")
    assert read_report_file(path) is None

    path.write_text("{}", encoding="utf-8")
    assert read_report_file(path) is None

    assert read_report(tmp_path, "missing/repo") is None


def test_list_and_load_reports_sort_newest_first_and_skip_bad_files(tmp_path):
    reports_dir = tmp_path / "reports"
    _write(reports_dir, "o/old", generated_at="2026-12-01T00:00:00+00:00")
    _write(reports_dir, "o/new", generated_at="2026-12-25T00:00:00+00:00")
    _write(reports_dir, "o/mid", generated_at="2026-12-10T00:00:00+00:00")
    (reports_dir / "broken.json").write_text("{nope", encoding="utf-8")
    (reports_dir / "notes.txt").write_text("ignored", encoding="utf-8")
    (reports_dir / "subdir.json").mkdir()

    summaries = list_reports(reports_dir)
    assert [item["full_name"] for item in summaries] == ["o/new", "o/mid", "o/old"]
    assert [item["generated_at"] for item in summaries] == [
        "2026-12-25T00:00:00+00:00",
        "2026-12-10T00:00:00+00:00",
        "2026-12-01T00:00:00+00:00",
    ]

    documents = load_all_reports(reports_dir)
    assert [doc["repo"]["full_name"] for doc in documents] == ["o/new", "o/mid", "o/old"]


def test_list_and_load_reports_handle_missing_directory(tmp_path):
    missing = tmp_path / "does-not-exist"
    assert list_reports(missing) == []
    assert load_all_reports(missing) == []
