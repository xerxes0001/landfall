from __future__ import annotations

import json
import os
import re
from pathlib import Path

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
DEFAULT_WATCHLIST = Path(".landfall/watchlist.json")


def validate_repo(repo: str) -> str:
    """Return the repo if it is ``owner/name`` shaped, otherwise raise."""
    candidate = repo.strip()
    if not REPO_RE.fullmatch(candidate):
        raise ValueError(
            f"invalid repository name: {repo!r}; expected owner/repo"
        )
    return candidate


class Watchlist:
    """An ordered, de-duplicated list of repositories kept on disk."""

    def __init__(
        self,
        path: Path | str = DEFAULT_WATCHLIST,
        *,
        enabled: bool = True,
    ) -> None:
        self.path = Path(path)
        self.enabled = enabled
        self._repos: list[str] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        entries: object = raw.get("repos") if isinstance(raw, dict) else raw
        if not isinstance(entries, list):
            return
        seen: set[str] = set()
        for entry in entries:
            if not isinstance(entry, str):
                continue
            candidate = entry.strip()
            if not REPO_RE.fullmatch(candidate) or candidate in seen:
                continue
            seen.add(candidate)
            self._repos.append(candidate)

    def _flush(self) -> None:
        if not self.enabled:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(
            json.dumps({"repos": self._repos}, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def list(self) -> list[str]:
        return list(self._repos)

    def __contains__(self, repo: object) -> bool:
        return repo in self._repos

    def __len__(self) -> int:
        return len(self._repos)

    def add(self, repo: str) -> bool:
        """Add a repository. Returns False when it was already watched."""
        candidate = validate_repo(repo)
        if candidate in self._repos:
            return False
        self._repos.append(candidate)
        self._flush()
        return True

    def remove(self, repo: str) -> bool:
        """Remove a repository. Returns False when it was not watched."""
        candidate = validate_repo(repo)
        if candidate not in self._repos:
            return False
        self._repos.remove(candidate)
        self._flush()
        return True


def read_repo_lines(path: Path | str) -> list[str]:
    """Read one ``owner/repo`` per line, ignoring blanks and ``#`` comments."""
    repos: list[str] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        entry = line.split("#", 1)[0].strip()
        if entry:
            repos.append(entry)
    return repos


def merge_repos(*groups: list[str]) -> list[str]:
    """De-duplicate several repo lists while keeping first-seen order."""
    merged: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for entry in group:
            candidate = entry.strip()
            if candidate and candidate not in seen:
                seen.add(candidate)
                merged.append(candidate)
    return merged
