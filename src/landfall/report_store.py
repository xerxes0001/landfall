from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger("landfall.reports")

REPORT_SUFFIX = ".json"


def report_id(repo: str) -> str:
    return repo.replace("/", "__")


def report_path(out_dir: Path | str, repo: str) -> Path:
    return Path(out_dir) / f"{report_id(repo)}{REPORT_SUFFIX}"


def split_report_id(value: str) -> tuple[str, str] | None:
    """Split ``owner__name`` back into its parts when it looks valid."""
    parts = value.split("__")
    if len(parts) != 2 or not all(parts):
        return None
    return parts[0], parts[1]


def read_report(out_dir: Path | str, repo: str) -> dict[str, Any] | None:
    path = report_path(out_dir, repo)
    return _read_document(path)


def read_report_file(path: Path) -> dict[str, Any] | None:
    return _read_document(path)


def _read_document(path: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    repo = raw.get("repo")
    score = raw.get("score")
    if not isinstance(repo, dict) or not isinstance(repo.get("full_name"), str):
        return None
    if not isinstance(score, dict):
        return None
    return raw


def summarise(document: dict[str, Any]) -> dict[str, Any]:
    """Return the small metadata record the UI needs for lists."""
    repo = document.get("repo", {})
    score = document.get("score", {})
    window = document.get("window", {})
    newcomers = document.get("newcomers", {})
    return {
        "id": str(repo.get("full_name", "")).replace("/", "__"),
        "full_name": repo.get("full_name", ""),
        "stars": int(repo.get("stars", 0) or 0),
        "generated_at": document.get("generated_at", ""),
        "tool_version": document.get("tool_version", ""),
        "score": int(score.get("total", 0) or 0),
        "verdict": score.get("verdict", "dont"),
        "confidence": score.get("confidence", "low"),
        "degraded": bool(document.get("degraded", False)),
        "degraded_reasons": list(document.get("degraded_reasons", []) or []),
        "window_days": int(window.get("effective_days", 0) or 0),
        "newcomer_landings": int(newcomers.get("newcomer_landings", 0) or 0),
        "total_merged_prs": int(newcomers.get("total_merged_prs", 0) or 0),
    }


def list_reports(out_dir: Path | str) -> list[dict[str, Any]]:
    """Summaries of every readable report in ``out_dir``, newest first."""
    directory = Path(out_dir)
    if not directory.is_dir():
        return []
    summaries: list[dict[str, Any]] = []
    for path in sorted(directory.glob(f"*{REPORT_SUFFIX}")):
        document = read_report_file(path)
        if document is None:
            logger.info("skipping unreadable report %s", path)
            continue
        summaries.append(summarise(document))
    summaries.sort(
        key=lambda item: (str(item.get("generated_at", "")), item["full_name"]),
        reverse=True,
    )
    return summaries


def load_all_reports(out_dir: Path | str) -> list[dict[str, Any]]:
    """Full documents of every readable report, newest first."""
    directory = Path(out_dir)
    if not directory.is_dir():
        return []
    documents: list[dict[str, Any]] = []
    for path in sorted(directory.glob(f"*{REPORT_SUFFIX}")):
        document = read_report_file(path)
        if document is not None:
            documents.append(document)
    documents.sort(
        key=lambda doc: (
            str(doc.get("generated_at", "")),
            str(doc.get("repo", {}).get("full_name", "")),
        ),
        reverse=True,
    )
    return documents
