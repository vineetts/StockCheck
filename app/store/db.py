"""SQLite connection and versioned migrations (SPEC §8.3).

Phase 1 needs only `cache` and `jobs`. Later phases append migrations here.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from app.config import data_dir

MIGRATIONS = [
    """
    CREATE TABLE cache (
        key TEXT PRIMARY KEY, fetched_at REAL NOT NULL, ttl_s REAL NOT NULL, payload_json TEXT NOT NULL);
    CREATE TABLE jobs (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, progress TEXT NOT NULL DEFAULT '',
        started_at REAL, ended_at REAL, result_json TEXT, error TEXT);
    """,
]


def default_path() -> Path:
    return data_dir() / "stockcheck.db"


class Database:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else default_path()
        with self.connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
        self._migrate()

    @contextmanager
    def connect(self):
        """One short-lived connection per operation, so any thread may use it."""
        con = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            yield con
        finally:
            con.close()

    def _migrate(self):
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")      # one process migrates; others wait
            try:
                version = con.execute("PRAGMA user_version").fetchone()[0]
                for i, script in enumerate(MIGRATIONS[version:], start=version + 1):
                    for statement in filter(str.strip, script.split(";")):
                        con.execute(statement)
                    con.execute(f"PRAGMA user_version = {i}")
                con.execute("COMMIT")
            except BaseException:
                con.execute("ROLLBACK")
                raise
