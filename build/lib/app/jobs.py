"""Background job runner (SPEC §3.3): long work runs off the Streamlit request thread in a
thread pool, writing status and progress to SQLite. The UI polls `status()`.

Python result objects are also kept in memory (same process) so the UI can render them
without a round trip through JSON; the JSON summary in `jobs.result_json` is the durable record.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable

from app.store.db import Database


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class JobStatus:
    id: str
    kind: str
    status: str  # queued | running | done | failed
    progress: float
    message: str
    started_at: str | None
    ended_at: str | None
    error: str | None
    result_json: dict | None


class JobRunner:
    def __init__(self, db: Database, max_workers: int = 4):
        self.db = db
        self.pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="job")
        self._results: dict[str, Any] = {}
        self._lock = threading.Lock()

    def _update(self, job_id: str, **cols):
        sets = ", ".join(f"{k} = ?" for k in cols)
        self.db.execute(f"UPDATE jobs SET {sets} WHERE id = ?", (*cols.values(), job_id))

    def submit(self, kind: str, fn: Callable[[Callable[[float, str], None]], Any],
               summarise: Callable[[Any], dict] | None = None) -> str:
        """Run fn(progress) in the background. fn returns the result object."""
        job_id = uuid.uuid4().hex[:12]
        self.db.execute("INSERT INTO jobs (id, kind, status, progress) VALUES (?, ?, 'queued', ?)",
                        (job_id, kind, json.dumps({"fraction": 0.0, "message": "queued"})))

        def progress(fraction: float, message: str):
            self._update(job_id, progress=json.dumps({"fraction": round(fraction, 3), "message": message}))

        def run():
            self._update(job_id, status="running", started_at=_now())
            try:
                result = fn(progress)
                with self._lock:
                    self._results[job_id] = result
                summary = summarise(result) if summarise else None
                self._update(job_id, status="done", ended_at=_now(),
                             progress=json.dumps({"fraction": 1.0, "message": "done"}),
                             result_json=json.dumps(summary, default=str) if summary is not None else None)
            except Exception as e:
                self._update(job_id, status="failed", ended_at=_now(), error=f"{type(e).__name__}: {e}",
                             result_json=json.dumps({"traceback": traceback.format_exc()[-4000:]}))

        self.pool.submit(run)
        return job_id

    def status(self, job_id: str) -> JobStatus | None:
        rows = self.db.query("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if not rows:
            return None
        r = rows[0]
        prog = json.loads(r["progress"] or "{}")
        return JobStatus(r["id"], r["kind"], r["status"], prog.get("fraction", 0.0), prog.get("message", ""),
                         r["started_at"], r["ended_at"], r["error"],
                         json.loads(r["result_json"]) if r["result_json"] else None)

    def result(self, job_id: str) -> Any:
        with self._lock:
            return self._results.get(job_id)

    def shutdown(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
