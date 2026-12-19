from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS repo_meta (
  full_name     TEXT PRIMARY KEY,
  github_id     INTEGER,
  stars         INTEGER,
  default_branch TEXT,
  archived      INTEGER,
  forks         INTEGER,
  open_issues   INTEGER,
  fetched_at    TEXT NOT NULL,
  etag          TEXT,
  payload       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS merged_pr (
  repo        TEXT NOT NULL,
  window_start TEXT NOT NULL,
  number      INTEGER NOT NULL,
  author_login TEXT NOT NULL,
  author_type TEXT,
  author_association TEXT,
  created_at  TEXT NOT NULL,
  merged_at   TEXT NOT NULL,
  title       TEXT,
  additions   INTEGER,
  changed_files INTEGER,
  PRIMARY KEY (repo, window_start, number)
);
CREATE INDEX IF NOT EXISTS idx_merged_pr_author ON merged_pr (repo, author_login);

CREATE TABLE IF NOT EXISTS author_first_merge (
  repo        TEXT NOT NULL,
  login       TEXT NOT NULL,
  before_date TEXT NOT NULL,
  had_prior   INTEGER NOT NULL,
  method      TEXT NOT NULL,
  checked_at  TEXT NOT NULL,
  PRIMARY KEY (repo, login, before_date)
);

CREATE TABLE IF NOT EXISTS file_blob (
  repo     TEXT NOT NULL,
  path     TEXT NOT NULL,
  sha      TEXT NOT NULL,
  fetched_at TEXT NOT NULL,
  content  TEXT NOT NULL,
  PRIMARY KEY (repo, path, sha)
);

CREATE TABLE IF NOT EXISTS llm_run (
  input_sha    TEXT NOT NULL,
  task         TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  model        TEXT NOT NULL,
  created_at   TEXT NOT NULL,
  output       TEXT,
  valid        INTEGER NOT NULL,
  error        TEXT,
  PRIMARY KEY (input_sha, task, prompt_version, model)
);

CREATE TABLE IF NOT EXISTS analysis (
  id           TEXT PRIMARY KEY,
  repo         TEXT NOT NULL,
  window_start TEXT NOT NULL,
  window_end   TEXT NOT NULL,
  computed_at  TEXT NOT NULL,
  tool_version TEXT NOT NULL,
  score        INTEGER,
  confidence   TEXT,
  result       TEXT NOT NULL
);
"""

TABLES = (
    "analysis",
    "llm_run",
    "file_blob",
    "author_first_merge",
    "merged_pr",
    "repo_meta",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: Path | str = Path(".landfall/cache.db")) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.hits = 0
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA_SQL)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def clear(self) -> None:
        for table in TABLES:
            self._conn.execute(f"DELETE FROM {table}")
        self._conn.commit()
        self.hits = 0

    def get_file_blob(self, repo: str, path: str, sha: str) -> str | None:
        row = self._conn.execute(
            "SELECT content FROM file_blob WHERE repo = ? AND path = ? AND sha = ?",
            (repo, path, sha),
        ).fetchone()
        if row is None:
            return None
        self.hits += 1
        return str(row["content"])

    def put_file_blob(self, repo: str, path: str, sha: str, content: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO file_blob "
            "(repo, path, sha, fetched_at, content) VALUES (?, ?, ?, ?, ?)",
            (repo, path, sha, _utc_now(), content),
        )
        self._conn.commit()

    def get_llm_run(
        self,
        input_sha: str,
        task: str,
        prompt_version: str,
        model: str,
    ) -> str | None:
        row = self._conn.execute(
            "SELECT output, valid FROM llm_run WHERE input_sha = ? AND task = ? "
            "AND prompt_version = ? AND model = ?",
            (input_sha, task, prompt_version, model),
        ).fetchone()
        if row is None or not row["valid"] or row["output"] is None:
            return None
        self.hits += 1
        return str(row["output"])

    def put_llm_run(
        self,
        input_sha: str,
        task: str,
        prompt_version: str,
        model: str,
        output: dict[str, Any] | None,
        *,
        valid: bool = True,
        error: str | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO llm_run "
            "(input_sha, task, prompt_version, model, created_at, output, valid, error) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                input_sha,
                task,
                prompt_version,
                model,
                _utc_now(),
                None if output is None else json.dumps(output, ensure_ascii=False),
                1 if valid else 0,
                error,
            ),
        )
        self._conn.commit()
