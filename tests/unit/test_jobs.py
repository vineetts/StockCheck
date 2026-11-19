"""Background job runner (§3.3)."""
import time

from app.jobs import JobRunner
from app.store.db import Database


def wait(r, jid, timeout=5):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = r.status(jid)
        if s.status in ("done", "failed"):
            return s
        time.sleep(0.01)
    raise TimeoutError


def test_job_success_progress_and_result():
    r = JobRunner(Database())

    def work(progress):
        progress(0.5, "halfway")
        return {"answer": 42}
    jid = r.submit("test", work, summarise=lambda x: x)
    s = wait(r, jid)
    assert s.status == "done" and s.progress == 1.0 and s.result_json == {"answer": 42}
    assert r.result(jid) == {"answer": 42} and s.started_at and s.ended_at


def test_job_failure_recorded():
    r = JobRunner(Database())

    def work(progress):
        raise ValueError("bad ticker")
    s = wait(r, r.submit("test", work))
    assert s.status == "failed" and "bad ticker" in s.error
