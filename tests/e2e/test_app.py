"""The real app through Streamlit's AppTest, with only the data provider replaced (SPEC §14.1.8)."""
import threading
import time

import pytest
from streamlit import config
from streamlit.testing.v1 import AppTest

from app.config import ROOT
from app.data.cache import Cache
from app.data.service import DataService
from app.store.db import Database
from app.store.jobs import JobRunner
from tests.fixtures.companies import COMPANIES, NOW


@pytest.fixture
def app(tmp_path, provider, monkeypatch):
    from app.ui import runtime
    db = Database(tmp_path / "ui.db")
    services = (DataService(Cache(db, NOW.timestamp), provider), JobRunner(db))
    monkeypatch.setattr(runtime, "services", lambda: services)
    return AppTest.from_file(str(ROOT / "app/ui/main.py"), default_timeout=20)


def text(at):
    kinds = ("markdown", "caption", "info", "warning", "error", "success", "subheader")
    return "\n".join(str(e.value) for k in kinds for e in getattr(at, k))


@pytest.mark.parametrize("option, value, said", [
    ("server.address", None, "other devices"), ("server.address", "0.0.0.0", "other devices"),
    ("server.allowedHosts", [], "malicious websites"), ("server.allowedHosts", ["localhost", "*"], "malicious websites")])
def test_warns_when_the_app_is_exposed(app, option, value, said):
    """Also checks that the project's own settings are safe, because the first run uses them."""
    before = config.get_option(option)
    assert not [e for e in app.run().error if "no login" in e.value]
    try:
        config.set_option(option, value)
        warning, = [e.value for e in app.run().error if "no login" in e.value]
        assert said in warning
    finally:
        config.set_option(option, before)


def load(at, ticker, peers=""):
    at.run()
    at.sidebar.text_input[0].set_value(ticker)
    at.sidebar.text_input[1].set_value(peers)
    next(b for b in at.sidebar.button if b.label == "Analyse").click().run()
    for _ in range(100):
        if "job" not in at.session_state:
            break
        time.sleep(0.05)
        at.run()
    assert not at.exception, at.exception
    return at


def metrics(at):
    return {m.label: m.value for m in at.metric}


def test_empty_start(app):
    app.run()
    assert not app.exception and "enter a ticker" in text(app)
    assert "not financial or tax advice" in text(app) and "Brian Feroldi" in text(app)


@pytest.mark.parametrize("symbol", [s for s in COMPANIES if not s.startswith("PEER")])
def test_every_fixture_displays(app, symbol):
    load(app, symbol, "PEERA, PEERB")
    assert len(app.tabs) == 9
    want = {"NOPX": "Blocked", "NOSH": "Blocked", "MATR": "Buy", "DECL": "Watch", "GAPS": "Watch"}.get(symbol)
    if want:
        assert f"**{want}.**" in text(app)


def test_override_changes_the_result(app):
    load(app, "MATR")
    assert "**Buy.**" in text(app)
    before = metrics(app)["Business score"]
    next(n for n in app.sidebar.number_input if n.label == "Moat score").set_value(0.0).run()
    assert not app.exception and metrics(app)["Business score"] != before and "Moat score (yours)" in metrics(app)
    next(s for s in app.sidebar.selectbox if s.label == "Lifecycle phase").set_value(5).run()
    assert metrics(app)["Phase"] == "5 of 5" and "**Buy.**" not in text(app)


def button(at, label):
    return next(b for b in [*at.button, *at.sidebar.button] if b.label == label)


def finish(at):
    for _ in range(100):
        if "job" not in at.session_state:
            break
        time.sleep(0.05)
        at.run()
    assert not at.exception, at.exception


def test_overrides_and_notes_survive_refresh_and_another_stock(app):
    load(app, "MATR")
    growth = lambda: next(n for n in app.sidebar.number_input if n.label == "Early growth (%)")
    thesis = lambda: next(t for t in app.text_area if t.label == "Your thesis")
    growth().set_value(12.0).run()
    thesis().set_value("Steady").run()
    button(app, "Refresh data").click().run()
    finish(app)
    assert growth().value == 12.0 and thesis().value == "Steady"
    load(app, "LEVR")
    assert growth().value is None and "rests on your overrides" not in text(app)
    load(app, "MATR", "PEERA")
    assert growth().value == 12.0 and thesis().value == "Steady"
    assert "rests on your overrides: early growth" in text(app)


def test_ticker_survives_a_market_change(app):
    app.run()
    app.sidebar.selectbox[0].set_value("AU")
    app.sidebar.text_input[0].set_value("MINE")
    button(app, "Analyse").click().run()
    finish(app)
    assert "MINE" in text(app) and len(app.tabs) == 9


def test_network_errors_are_in_plain_words(app, provider):
    provider.fail = {"info"}
    load(app, "MATR")
    assert "could not be reached" in text(app) and "ConnectionError" not in text(app)


def test_unknown_ticker(app):
    load(app, "NOPE")
    assert "Check the ticker" in text(app) and not app.metric


def test_page_does_not_wait_for_the_network(app, provider):
    release = threading.Event()
    original = provider.info
    provider.info = lambda symbol: release.wait(10) and original(symbol)
    app.run()
    app.sidebar.text_input[0].set_value("MATR")
    start = time.time()
    next(b for b in app.sidebar.button if b.label == "Analyse").click().run()
    assert time.time() - start < 5 and "MATR: " in text(app)
    release.set()


def test_not_built_yet_is_labelled(app):
    load(app, "MATR")
    t = text(app)
    assert t.count("Phase 3") >= 4 and "Saving arrives in Phase 2" in t
