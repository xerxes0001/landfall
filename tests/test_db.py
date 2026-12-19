from __future__ import annotations

import json
import sqlite3

from landfall.store.db import Database


def test_database_creates_all_tables_from_the_spec(tmp_path):
    path = tmp_path / "nested" / "cache.db"
    db = Database(path)
    assert path.exists()

    conn = sqlite3.connect(path)
    names = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    conn.close()
    assert {
        "repo_meta",
        "merged_pr",
        "author_first_merge",
        "file_blob",
        "llm_run",
        "analysis",
    } <= names
    db.close()


def test_file_blob_is_immutable_and_persists_across_connections(tmp_path):
    path = tmp_path / "cache.db"
    db = Database(path)
    assert db.get_file_blob("o/r", "CONTRIBUTING.md", "sha1") is None
    assert db.hits == 0

    db.put_file_blob("o/r", "CONTRIBUTING.md", "sha1", "first content")
    assert db.get_file_blob("o/r", "CONTRIBUTING.md", "sha1") == "first content"
    assert db.hits == 1
    assert db.get_file_blob("o/r", "CONTRIBUTING.md", "sha2") is None
    assert db.hits == 1
    db.close()

    reopened = Database(path)
    assert (
        reopened.get_file_blob("o/r", "CONTRIBUTING.md", "sha1")
        == "first content"
    )
    assert reopened.hits == 1
    reopened.close()


def test_llm_run_is_keyed_by_all_key_columns_and_returns_json(tmp_path):
    db = Database(tmp_path / "cache.db")
    payload = {
        "stance": "conditional",
        "confidence": 0.75,
        "quotes": [{"path": "CONTRIBUTING.md", "text": "AI is allowed for tests."}],
        "conditions": ["tests only"],
        "one_line": "AI is allowed for tests.",
    }
    db.put_llm_run("hash1", "ai_policy", "ai_policy.v1", "llama3.2:3b", payload)

    stored = db.get_llm_run("hash1", "ai_policy", "ai_policy.v1", "llama3.2:3b")
    assert stored is not None
    assert json.loads(stored) == payload
    assert db.hits == 1

    assert db.get_llm_run("hash1", "claim_gate", "ai_policy.v1", "llama3.2:3b") is None
    assert db.get_llm_run("hash1", "ai_policy", "ai_policy.v2", "llama3.2:3b") is None
    assert db.get_llm_run("hash1", "ai_policy", "ai_policy.v1", "other-model") is None
    assert db.get_llm_run("hash2", "ai_policy", "ai_policy.v1", "llama3.2:3b") is None
    assert db.hits == 1


def test_invalid_llm_run_is_not_returned_or_counted_as_hit(tmp_path):
    db = Database(tmp_path / "cache.db")
    db.put_llm_run(
        "hash1",
        "ai_policy",
        "ai_policy.v1",
        "llama3.2:3b",
        None,
        valid=False,
        error="malformed JSON twice",
    )
    assert db.get_llm_run("hash1", "ai_policy", "ai_policy.v1", "llama3.2:3b") is None
    assert db.hits == 0
    db.close()


def test_clear_removes_all_rows_and_resets_hits(tmp_path):
    db = Database(tmp_path / "cache.db")
    db.put_file_blob("o/r", "CONTRIBUTING.md", "s1", "text")
    db.put_llm_run("hash1", "ai_policy", "ai_policy.v1", "m", {"ok": True})
    db.get_file_blob("o/r", "CONTRIBUTING.md", "s1")
    db.get_llm_run("hash1", "ai_policy", "ai_policy.v1", "m")
    assert db.hits == 2

    db.clear()
    assert db.hits == 0
    assert db.get_file_blob("o/r", "CONTRIBUTING.md", "s1") is None
    assert db.get_llm_run("hash1", "ai_policy", "ai_policy.v1", "m") is None
    db.close()
