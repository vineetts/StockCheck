"""SQLite-backed cache with per-entry TTL (SPEC §5.3).

`get_or_fetch` returns fresh data when the cached entry is within its TTL, otherwise calls the
fetcher. If the fetcher fails and a stale entry exists, the stale entry is returned and flagged,
so the run degrades gracefully and the UI shows a staleness banner (§5.6).
"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from typing import Any, Callable

from app.store.db import Database


@dataclass
class CacheResult:
    payload: Any
    fetched_at: str
    ttl_s: int
    from_cache: bool
    stale: bool = False
    error: str | None = None


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Cache:
    def __init__(self, db: Database, clock: Callable[[], dt.datetime] = _utcnow):
        self.db = db
        self.clock = clock

    def get(self, key: str) -> CacheResult | None:
        rows = self.db.query("SELECT fetched_at, ttl_s, payload_json FROM cache WHERE key = ?", (key,))
        if not rows:
            return None
        r = rows[0]
        fetched = dt.datetime.fromisoformat(r["fetched_at"])
        age = (self.clock() - fetched).total_seconds()
        return CacheResult(json.loads(r["payload_json"]), r["fetched_at"], r["ttl_s"], True,
                           stale=age > r["ttl_s"])

    def put(self, key: str, payload: Any, ttl_s: int) -> CacheResult:
        fetched_at = self.clock().replace(microsecond=0).isoformat()
        self.db.execute(
            "INSERT INTO cache (key, fetched_at, ttl_s, payload_json) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET fetched_at=excluded.fetched_at, ttl_s=excluded.ttl_s, "
            "payload_json=excluded.payload_json",
            (key, fetched_at, int(ttl_s), json.dumps(payload, default=str)),
        )
        return CacheResult(payload, fetched_at, int(ttl_s), False)

    def invalidate(self, key: str) -> None:
        self.db.execute("DELETE FROM cache WHERE key = ?", (key,))

    def get_or_fetch(self, key: str, ttl_s: int, fetch: Callable[[], Any], *, offline: bool = False,
                     is_valid: Callable[[CacheResult], bool] | None = None) -> CacheResult:
        cached = self.get(key)
        if cached and (offline or (not cached.stale and (is_valid is None or is_valid(cached)))):
            return cached
        if offline:
            raise LookupError(f"offline mode and nothing cached for {key}")
        try:
            payload = fetch()
        except Exception as e:  # graceful degradation to stale data
            if cached:
                cached.stale = True
                cached.error = f"{type(e).__name__}: {e}"
                return cached
            raise
        return self.put(key, payload, ttl_s)
