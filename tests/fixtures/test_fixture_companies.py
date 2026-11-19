"""Fixture companies (§14.1.3): every fixture runs, degrades gracefully and never invents values."""
import math
import time

import pytest

from app.config import load_config
from app.core.overrides import Overrides
from app.data.cache import Cache
from app.data.yahoo import YahooSource
from app.pipeline import analyse, fetch
from app.store.db import Database
from tests.fixtures import companies as F
from tests.fixtures.fake_yf import FakeTicker, FakeYahoo, gbp_company


@pytest.mark.parametrize("name", list(F.ALL))
def test_fixture_runs_and_never_invents(name):
    a = analyse(F.fetched(F.ALL[name]()), Overrides(), load_config())
    assert a.decision.decision in ("Buy", "Watch", "Pass", "Blocked")
    for f in a.provenance():
        if f.ok:
            assert not math.isnan(f.value) and not math.isinf(f.value), f.label
            assert f.prov.source, f.label
        else:
            assert f.reason, f"{f.label} is missing without a reason"
    for k, m in a.methods.items():
        assert m.value.ok or m.value.reason, k
    for c in a.checks:
        assert c.status in ("pass", "warn", "fail", "na")
        if c.status == "na":
            assert c.reason
    if a.fair_value.ok:
        assert a.method_weights.total == pytest.approx(100)


def test_short_history_never_buy():
    co = F.short_history()
    co.price = F.fig(1.0, F.YAHOO, "price", unit="USD")  # absurdly cheap
    a = analyse(F.fetched(co), Overrides(phase=4), load_config())
    assert a.decision.decision != "Buy"


def test_no_price_blocks():
    a = analyse(F.fetched(F.no_price()), Overrides(), load_config())
    assert a.decision.decision == "Blocked" and a.gate1.blocked


def test_non_aud_reporting_currency_through_adapter():
    """ASX-listed (AUD price) company reporting in USD: statements converted at live FX."""
    cfg = load_config()
    t = FakeTicker("BHP.AX", info={"currentPrice": 45.0, "currency": "AUD", "financialCurrency": "USD",
                                   "sharesOutstanding": 5e9, "industry": "Other Industrial Metals & Mining",
                                   "sector": "Basic Materials"},
                   income={"Total Revenue": [55e9, 54e9, 60e9], "Operating Income": [20e9, 22e9, 30e9],
                           "Net Income Common Stockholders": [9e9, 8e9, 13e9]},
                   cashflow={"Operating Cash Flow": [19e9, 18e9, 22e9], "Capital Expenditure": [-9e9, -8e9, -7e9]},
                   balance={"Ordinary Shares Number": [5e9] * 3, "Total Debt": [20e9] * 3,
                            "Cash Cash Equivalents And Short Term Investments": [12e9] * 3},
                   closes=[44.0] * 252)
    fy = FakeYahoo({"BHP.AX": t, "USDAUD=X": FakeTicker("USDAUD=X", fx_rate=1.5)})
    src = YahooSource(Cache(Database()), cfg, ticker_factory=fy, search_fn=lambda q: [])
    a = analyse(fetch("BHP.AX", [], src, None, cfg), Overrides(), cfg)
    rev = a.company.s("revenue")
    assert next(iter(rev.values())).value == pytest.approx(55e9 * 1.5)
    assert a.company.currency == "AUD" and a.company.fin_currency == "USD"
    assert a.sector.miner and not a.gate1.blocked
    assert a.recon.status == "skipped" and not a.recon.warn  # non-US: not applicable in Phase 1


def test_gbp_priced_company_end_to_end():
    cfg = load_config()
    fy = FakeYahoo({"SHEL.L": gbp_company(), "USDGBP=X": FakeTicker("USDGBP=X", fx_rate=0.8)})
    src = YahooSource(Cache(Database()), cfg, ticker_factory=fy, search_fn=lambda q: [])
    a = analyse(fetch("SHEL.L", [], src, None, cfg), Overrides(), cfg)
    assert a.company.price.value == 25.0
    assert a.metrics.val("eps") == pytest.approx(20e9 * 0.8 / 6e9)


def test_numbers_only_run_under_15_seconds():
    """§15 Phase 1 acceptance: numbers-only run < 15 s (offline; live timing in tests/contract)."""
    cfg = load_config()
    from tests.fixtures.fake_yf import us_company
    fy = FakeYahoo({"ACME": us_company(), "PEER1": us_company("PEER1"), "PEER2": us_company("PEER2")})
    src = YahooSource(Cache(Database()), cfg, ticker_factory=fy, search_fn=lambda q: [])
    t0 = time.perf_counter()
    a = analyse(fetch("ACME", ["PEER1", "PEER2"], src, None, cfg), Overrides(peers=["PEER1", "PEER2"]), cfg)
    assert time.perf_counter() - t0 < 15
    assert a.compute_seconds < 1.0
