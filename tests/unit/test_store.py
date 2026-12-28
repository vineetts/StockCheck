import sqlite3
import threading
import time

from app.store.db import MIGRATIONS, Database
from app.store.jobs import JobRunner


def wait(jobs, job_id):
    for _ in range(200):
        job = jobs.get(job_id)
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(0.01)
    raise AssertionError("job did not finish")


def test_migrations_run_once_and_use_wal(tmp_path):
    for _ in range(2):
        db = Database(tmp_path / "a.db")
    with sqlite3.connect(tmp_path / "a.db") as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert db


def test_job_runs_off_the_calling_thread_and_reports(tmp_path):
    jobs = JobRunner(Database(tmp_path / "a.db"))
    release = threading.Event()

    def work(progress):
        progress("Halfway")
        release.wait(5)
        return {"thread": threading.current_thread().name}
    job_id = jobs.submit("test", work)
    for _ in range(200):
        if jobs.get(job_id)["progress"] == "Halfway":
            break
        time.sleep(0.01)
    assert jobs.get(job_id)["status"] == "running"
    release.set()
    assert wait(jobs, job_id)["result"]["thread"].startswith("job")
    assert jobs.get("missing") is None


def test_failed_and_interrupted_jobs(tmp_path):
    db = Database(tmp_path / "a.db")
    jobs = JobRunner(db)
    job = wait(jobs, jobs.submit("test", lambda progress: 1 / 0))
    assert job["status"] == "failed" and "division" in job["error"]
    with db.connect() as con:
        con.execute("INSERT INTO jobs(id, kind, status) VALUES ('old', 'x', 'running')")
    assert JobRunner(db).get("old")["status"] == "failed"
