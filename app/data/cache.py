"""TTL cache in SQLite (SPEC §5.3). Expired entries are kept as an offline fallback."""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

from app.store.db import Database

log = logging.getLogger(__name__)


def plain_error(exc: Exception) -> str:
    """An error in words for the page. The full error goes to the log."""
    log.warning("Fetch failed: %s: %s", type(exc).__name__, exc)
    names = " ".join(t.__name__ for t in type(exc).__mro__)
    if any(w in names for w in ("Connect", "Timeout", "DNS", "Proxy", "Transport", "RequestException", "RequestsError")):
        return "could not be reached, check your internet connection and try again"
    if "RateLimit" in names or "429" in str(exc):
        return "is limiting requests, wait a few minutes and try again"
    if "403" in str(exc):
        return "refused the request"
    if "JSON" in names or "json" in str(exc):
        return "sent an answer that could not be read"
    return str(exc).splitlines()[0][:160].rstrip(".") if str(exc) else type(exc).__name__


@dataclass(frozen=True)
class Cached:
    payload: Any
    fetched_at: float
    status: str             # "fetched", "cached" or "stale"
    error: str = ""


class Cache:
    def __init__(self, db: Database, clock: Callable[[], float] = time.time):
        self.db, self.clock = db, clock

    def get(self, key: str) -> tuple[Any, float, float] | None:
        with self.db.connect() as con:
            row = con.execute("SELECT * FROM cache WHERE key = ?", (key,)).fetchone()
        return (json.loads(row["payload_json"]), row["fetched_at"], row["ttl_s"]) if row else None

    def put(self, key: str, payload, ttl_s: float) -> float:
        now = self.clock()
        with self.db.connect() as con:
            con.execute("INSERT OR REPLACE INTO cache VALUES (?, ?, ?, ?)",
                        (key, now, ttl_s, json.dumps(payload, allow_nan=False)))
        return now

    def fetch(self, key: str, ttl_s: float | Callable[[Any], float], load: Callable[[], Any], *, force: bool = False,
              still_good: Callable[[Any], bool] = lambda payload: True) -> Cached:
        """`ttl_s` may depend on the payload. Fresh cache entry, else load; if loading fails, an expired entry marked stale."""
        hit = self.get(key)
        if hit and not force and self.clock() - hit[1] < hit[2] and still_good(hit[0]):
            return Cached(hit[0], hit[1], "cached")
        try:
            payload = load()
        except Exception as exc:
            if hit:
                return Cached(hit[0], hit[1], "stale", plain_error(exc))
            raise
        ttl = ttl_s(payload) if callable(ttl_s) else ttl_s
        return Cached(payload, self.put(key, payload, ttl), "fetched")
