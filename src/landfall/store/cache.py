from __future__ import annotations

import json
import os
import time
from datetime import date
from pathlib import Path
from typing import Any


class Cache:
    """A small JSON cache. Phase 1 uses one file; later phases move to SQLite."""

    def __init__(self, path: Path | str, *, enabled: bool = True) -> None:
        self.path = Path(path)
        self.enabled = enabled
        self.hits = 0
        self._data: dict[str, dict[str, Any]] = {
            "etag": {},
            "search": {},
            "author": {},
        }
        self._load()

    def _load(self) -> None:
        if not self.enabled or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        for key in self._data:
            value = raw.get(key)
            if isinstance(value, dict):
                self._data[key] = value

    def flush(self) -> None:
        if not self.enabled:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(
            json.dumps(self._data, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def clear(self) -> None:
        self._data = {"etag": {}, "search": {}, "author": {}}
        self.hits = 0
        self.flush()

    def get_etag(self, key: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        entry = self._data["etag"].get(key)
        return entry if isinstance(entry, dict) else None

    def set_etag(
        self,
        key: str,
        etag: str | None,
        body: Any,
        fetched_at: float | None = None,
    ) -> None:
        if not self.enabled:
            return
        self._data["etag"][key] = {
            "etag": etag,
            "body": body,
            "fetched_at": time.time() if fetched_at is None else fetched_at,
        }

    @staticmethod
    def _search_key(repo: str, start: date, page: int) -> str:
        return f"{repo}|{start.isoformat()}|{page}"

    def get_search(self, repo: str, start: date, page: int) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        entry = self._data["search"].get(self._search_key(repo, start, page))
        if not isinstance(entry, dict) or entry.get("incomplete_results"):
            return None
        self.hits += 1
        return entry

    def set_search(
        self,
        repo: str,
        start: date,
        page: int,
        total_count: int,
        items: list[dict[str, Any]],
        incomplete_results: bool,
    ) -> None:
        if not self.enabled or incomplete_results:
            return
        self._data["search"][self._search_key(repo, start, page)] = {
            "total_count": total_count,
            "items": items,
            "incomplete_results": incomplete_results,
            "fetched_at": time.time(),
        }

    @staticmethod
    def _author_key(repo: str, login: str, before: date) -> str:
        return f"{repo}|{login}|{before.isoformat()}"

    def get_author(self, repo: str, login: str, before: date) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        entry = self._data["author"].get(self._author_key(repo, login, before))
        if not isinstance(entry, dict):
            return None
        self.hits += 1
        return entry

    def set_author(
        self,
        repo: str,
        login: str,
        before: date,
        had_prior: bool,
        method: str,
    ) -> None:
        if not self.enabled:
            return
        self._data["author"][self._author_key(repo, login, before)] = {
            "had_prior": bool(had_prior),
            "method": method,
            "checked_at": time.time(),
        }
