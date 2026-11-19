"""End-to-end: Portfolio performance page with fake history (Streamlit AppTest)."""
import time
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from app.config import load_config
from app.data.cache import Cache
from app.data.edgar import EdgarSource
from app.data.history import HistorySource
from app.data.trades import Trade
from app.data.yahoo import YahooSource
from app.jobs import JobRunner
from app.services import Services
from app.store.db import Database
from app.store.trades import WhatIf
from tests.fixtures.fake_history import Factory, standard_tickers

PAGE = str(Path(__file__).resolve().parents[2] / "tests" / "e2e" / "perf_app.py")


@pytest.fixture
def svc():
    cfg = load_config()
    db = Database()
    cache = Cache(db)
    fac = Factory(standard_tickers())
    return Services(cfg, db, cache, YahooSource(cache, cfg, ticker_factory=fac), EdgarSource(cache, cfg, None),
                    JobRunner(db), history=HistorySource(cache, cfg, ticker_factory=fac))


def run(svc):
    at = AppTest.from_file(PAGE, default_timeout=30)
    at.session_state["_services"] = svc
    at.run()
    for _ in range(100):
        if "perf_mh" in at.session_state or not svc.trades.list() and not svc.whatifs.list():
            break
        time.sleep(0.05)
        at.run()
    at.run()
    return at


def alltext(at):
    return " ".join([m.value for m in at.markdown] + [str(m.value) for m in at.metric] + [c.value for c in at.caption]
                    + [w.value for w in at.warning] + [i.value for i in at.info])


def test_empty_state(svc):
    at = run(svc)
    assert not at.exception
    assert "Upload your trade history" in alltext(at)


def test_performance_with_trades_and_whatif(svc):
    svc.trades.add_many([Trade("AAA.AX", "2024-01-02", "BUY", 100, 10.0, 10.0, "AUD"),
                         Trade("USS", "2024-01-02", "BUY", 10, 100.0, 0.0, "USD")])
    svc.whatifs.add(WhatIf("AAA.AX", "2024-01-02", amount=1000, projection_date="2030-12-31"))
    at = run(svc)
    assert not at.exception, at.exception
    first = {}
    for m in at.metric:  # the portfolio summary comes first; what-if cards follow
        first.setdefault(m.label, m.value)
    assert first["Total return"] == "$500"  # 240 + 260 on the hand-calculated fixtures
    assert first["Dividends"] == "$50"
    assert [m.value for m in at.metric if m.label == "Total return"][1] == "$250"  # the what-if
    at.selectbox(key="perf_by").set_value("region").run()
    assert not at.exception
    at.radio(key="perf_mode").set_value("Financial year").run()
    assert not at.exception and "FY" in alltext(at)
    t = alltext(at)
    assert "not forecasts" in t and "CAPM" in t


def test_unknown_ticker_is_excluded_not_invented(svc):
    svc.trades.add_many([Trade("AAA.AX", "2024-01-02", "BUY", 100, 10.0, 0, "AUD"),
                         Trade("NOPE.AX", "2024-01-02", "BUY", 1, 1.0, 0, "AUD")])
    at = run(svc)
    assert not at.exception
    import re
    shown = [re.sub(r"\\(.)", r"\1", w.value) for w in at.warning]  # AppTest returns the escaped Markdown source
    assert any("NOPE.AX" in w and "left out" in w for w in shown)
