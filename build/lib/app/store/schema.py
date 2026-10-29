"""Versioned schema migrations. Append new versions; never edit an applied one."""

MIGRATIONS: list[tuple[int, list[str]]] = [
    (1, [
        """CREATE TABLE IF NOT EXISTS cache (
            key TEXT PRIMARY KEY,
            fetched_at TEXT NOT NULL,
            ttl_s INTEGER NOT NULL,
            payload_json TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            progress TEXT,
            started_at TEXT,
            ended_at TEXT,
            result_json TEXT,
            error TEXT
        )""",
    ]),
]
