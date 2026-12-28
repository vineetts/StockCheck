"""Background jobs that report progress and results through SQLite (SPEC §3.3)."""
from __future__ import annotations

import json
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from app.store.db import Database

log = logging.getLogger(__name__)


class JobRunner:
    def __init__(self, db: Database, workers: int = 2):
        self.db = db
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="job")
        with db.connect() as con:       # anything still open belongs to a process that has gone
            con.execute("UPDATE jobs SET status='failed', error='The app closed before this finished.', "
                        "ended_at=? WHERE status IN ('queued','running')", (time.time(),))

    def submit(self, kind: str, work: Callable[[Callable[[str], None]], Any]) -> str:
        """Run `work(progress)` in the background. Its return value must be JSON-serialisable."""
        job_id = uuid.uuid4().hex
        with self.db.connect() as con:
            con.execute("INSERT INTO jobs(id, kind, status, progress, started_at) VALUES (?,?,'queued','Queued',?)",
                        (job_id, kind, time.time()))
        self.pool.submit(self._run, job_id, work)
        return job_id

    def _set(self, job_id: str, **fields):
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.db.connect() as con:
            con.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))

    def _run(self, job_id: str, work):
        try:
            self._set(job_id, status="running", progress="Starting")
            result = json.dumps(work(lambda text: self._set(job_id, progress=text)))
            self._set(job_id, status="done", progress="Done", result_json=result, ended_at=time.time())
        except Exception as exc:
            log.exception("Job %s failed", job_id)
            self._set(job_id, status="failed", error=str(exc) or type(exc).__name__, ended_at=time.time())

    def get(self, job_id: str) -> dict | None:
        with self.db.connect() as con:
            row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        job = dict(row)
        job["result"] = json.loads(job.pop("result_json") or "null")
        return job
