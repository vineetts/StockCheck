"""Opt-in checks against the real services: pytest -m live (SPEC §14.1.9)."""
import os
import time

import pytest

from app.core.analysis import analyse
from app.data.cache import Cache
from app.data.edgar import EdgarClient
from app.data.service import DataService
from app.data.yahoo import YahooProvider
from app.store.db import Database

pytestmark = pytest.mark.live
SEC = os.environ.get("SEC_USER_AGENT")         # read before the fixture that hides secrets from tests


@pytest.mark.parametrize("symbol, ccy, fin", [("AAPL", "USD", "USD"), ("BHP.AX", "AUD", "USD"), ("SHEL.L", "GBp", "USD")])
def test_yahoo_shapes(symbol, ccy, fin):
    p = YahooProvider()
    info, stm = p.info(symbol), p.statements(symbol)
    assert info["currency"] == ccy and info["financialCurrency"] == fin
    assert (info.get("currentPrice") or info["regularMarketPrice"]) > 0
    assert len(stm["income"]["Total Revenue"]) >= 3 and stm["balance"] and stm["cashflow"]


def test_yahoo_exchange_rate():
    assert 0.8 < YahooProvider().fx("USD", "AUD")["rate"] < 2.5


@pytest.mark.skipif(not SEC, reason="SEC_USER_AGENT is not set")
def test_edgar_and_mismatch_rate(tmp_path):
    service = DataService(Cache(Database(tmp_path / "l.db")), edgar=EdgarClient(SEC))
    items = [r for s in ("AAPL", "KO", "HD", "CSCO", "LMT") for r in service.company(s).recon]
    assert len(items) >= 30
    bad = [r for r in items if r.status != "match"]
    print(f"\nMismatch rate {len(bad) / len(items):.0%}: " + "; ".join(f"{r.concept} {r.period} {r.gap:.1%}" for r in bad))


def test_numbers_only_run_is_under_15_seconds(tmp_path):
    service = DataService(Cache(Database(tmp_path / "l.db")))
    start = time.time()
    a = analyse(service.company("MSFT"), service.peers(["AAPL", "GOOGL", "ORCL"]))
    took = time.time() - start
    print(f"\n{took:.1f} s, {a.decision.label}")
    assert a.decision.label != "Blocked" and took < 15
