"""End-to-end: Analyse page with mocked network (Streamlit AppTest + fake data source), §14.1.8."""
import time
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from app.config import load_config
from app.data.cache import Cache
from app.data.edgar import EdgarSource
from app.data.yahoo import YahooSource
from app.jobs import JobRunner
from app.services import Services
from app.store.db import Database
from tests.fixtures.fake_yf import FakeYahoo, us_company

MAIN = str(Path(__file__).resolve().parents[2] / "app" / "ui" / "main.py")


@pytest.fixture
def svc():
    cfg = load_config()
    db = Database()
    cache = Cache(db)
    fy = FakeYahoo({"ACME": us_company(), "PEER1": us_company("PEER1", price=30)})
    src = YahooSource(cache, cfg, ticker_factory=fy, search_fn=lambda q: [{"symbol": "ACME", "type": "EQUITY"}])
    return Services(cfg, db, cache, src, EdgarSource(cache, cfg, None), JobRunner(db))


def run_analysis(svc, ticker="ACME", peers=""):
    at = AppTest.from_file(MAIN, default_timeout=30)
    at.session_state["_services"] = svc
    at.run()
    at.selectbox(key="market").set_value("US")
    at.text_input(key="raw").set_value(ticker)
    at.text_input(key="peers_raw").set_value(peers)
    at.run()
    at.button[0].click().run()
    for _ in range(100):  # the fetch runs in a background job; the page polls
        if "result" in at.session_state:
            break
        time.sleep(0.05)
        at.run()
    at.run()
    return at


def texts(at):
    """Displayed text: AppTest returns the Markdown source, so undo fmt.plain()'s escaping."""
    import re
    return re.sub(r"\\(.)", r"\1", _texts(at))


def _texts(at):
    return " ".join([m.value for m in at.markdown] + [h.value for h in at.subheader] + [str(m.value) for m in at.metric] + [m.value for m in at.caption]
                    + [e.value for e in at.info] + [e.value for e in at.warning] + [e.value for e in at.success]
                    + [e.value for e in at.error])


def test_landing_page(svc):
    at = AppTest.from_file(MAIN, default_timeout=30)
    at.session_state["_services"] = svc
    at.run()
    assert not at.exception
    assert "Decision aid, not financial or tax advice" in texts(at)
    assert "Stock Simplifier" in texts(at)


def test_analyse_flow_and_tabs(svc):
    at = run_analysis(svc, peers="PEER1")
    assert not at.exception, at.exception
    t = texts(at)
    assert "Acme Corp (ACME)" in t
    assert any(m.label == "Decision" for m in at.metric)
    assert len(at.tabs) == 9
    assert "Gate 1: data" in t and "Provenance of every figure" in t
    assert "Not saved" in t


def test_phase_override_changes_result(svc):
    at = run_analysis(svc)
    before = next(m.value for m in at.metric if m.label == "Phase")
    at.selectbox(key="ACME:phase").set_value("5").run()
    assert not at.exception
    after = next(m.value for m in at.metric if m.label == "Phase")
    assert after == "5 of 5" and after != before
    assert "overridden" in str(next(m for m in at.metric if m.label == "Phase").delta)


def test_area_score_override(svc):
    at = run_analysis(svc)
    at.checkbox(key="ACME:as_on:Moat").check().run()
    at.slider(key="ACME:as:Moat").set_value(0.5).run()
    assert not at.exception
    assert "your override 0.5 / 5" in texts(at)


def test_unknown_name_is_reported(svc):
    svc.source._search = lambda q: []
    at = run_analysis(svc, ticker="no such company")
    assert not at.exception
    assert any("No listed company matched" in e.value for e in at.error)


class FixtureSource:
    """MarketDataSource serving the synthetic fixture companies by symbol."""

    def __init__(self):
        from tests.fixtures import companies as F
        self.by_symbol = {fn().symbol: fn for fn in F.ALL.values()}

    def company(self, symbol):
        return self.by_symbol[symbol]()

    def peer(self, symbol):
        from app.data.company import PeerData
        return PeerData(symbol, "not found", ok=False, error="fixture")

    def search(self, query):
        return []


@pytest.mark.parametrize("symbol", ["STRT", "HYPR", "OPLV", "CAPR", "DECL", "BANK.AX", "REIT.AX", "MINE.AX",
                                    "NFCF", "NEW", "MISS", "NOPX"])
def test_every_fixture_renders(symbol):
    cfg = load_config()
    db = Database()
    cache = Cache(db)
    svc = Services(cfg, db, cache, FixtureSource(), EdgarSource(cache, cfg, None), JobRunner(db))
    at = run_analysis(svc, ticker=symbol)
    assert not at.exception, at.exception
    assert any(m.label == "Decision" for m in at.metric)
    if symbol == "NOPX":
        assert any("Blocked" in e.value for e in at.error)
