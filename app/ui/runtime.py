"""Process-wide services for the UI."""
from __future__ import annotations

import streamlit as st

from app.config import config
from app.data.cache import Cache
from app.data.service import DataService
from app.store.db import Database
from app.store.jobs import JobRunner


@st.cache_resource
def services() -> tuple[DataService, JobRunner]:
    db = Database()
    return DataService(Cache(db)), JobRunner(db, config()["jobs"]["workers"])


def fetch_job(symbol: str, peers: list[str], force: bool) -> str:
    """Fetch a company and its peers in the background; returns a job id to poll."""
    data, jobs = services()

    def work(progress):
        company = data.company(symbol, progress, force)
        return {"company": company.to_dict(), "peers": [p.to_dict() for p in data.peers(peers, progress)]}
    return jobs.submit("analyse", work)
