"""Data layer: cache, registry, resolution, Yahoo normalisation, EDGAR and reconciliation (§5)."""
import datetime as dt

import httpx
import pytest
import respx

from app.data import registry
from app.data.cache import Cache
from app.data.edgar import FACTS_URL, TICKERS_URL, EdgarSource, annual_facts, concept_values, debt_values
from app.data.fx import normalise_currency
from app.data.reconcile import reconcile_us
from app.data.resolve import resolve, to_symbol
from app.data.yahoo import YahooSource
from app.pipeline import analyse, fetch
from app.store.db import Database
from tests.fixtures.edgar_facts import TICKERS, acme_facts
from tests.fixtures.fake_yf import FakeTicker, FakeYahoo, gbp_company, us_company

UTC = dt.timezone.utc


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


# ---------------------------------------------------------------------- store and cache
def test_db_migrations_idempotent(tmp_path):
    db = Database(tmp_path / "x.db")
    assert db.migrate() == 1
    assert db.query("PRAGMA journal_mode")[0][0] == "wal"
    db.close()
    assert Database(tmp_path / "x.db").migrate() == 1


def test_cache_ttl_and_stale_fallback():
    clock = Clock(dt.datetime(2026, 1, 5, 12, tzinfo=UTC))
    c = Cache(Database(), clock)
    calls = []
    assert c.get_or_fetch("k", 60, lambda: calls.append(1) or {"v": 1}).payload == {"v": 1}
    assert c.get_or_fetch("k", 60, lambda: calls.append(1) or {"v": 2}).from_cache
    assert len(calls) == 1
    clock.t += dt.timedelta(seconds=61)

    def boom():
        raise ConnectionError("down")
    r = c.get_or_fetch("k", 60, boom)
    assert r.stale and r.payload == {"v": 1} and "down" in r.error
    with pytest.raises(ConnectionError):
        c.get_or_fetch("other", 60, boom)
    assert c.get_or_fetch("k", 60, boom, offline=True).payload == {"v": 1}


# ---------------------------------------------------------------------- registry
def test_registry_suffixes_and_markets():
    assert registry.market_for_symbol("BHP.AX").key == "AU"
    assert registry.market_for_symbol("AAPL").key == "US"
    assert registry.market_for_symbol("RELIANCE.NS").emerging
    assert registry.market_for_symbol("7203.T").currency == "JPY"
    assert {m.key for m in registry.MARKETS.values() if m.discovery_default} == {"AU", "US"}


def test_price_ttl_market_hours():
    au = registry.MARKETS["AU"]
    open_time = dt.datetime(2026, 10, 28, 1, 0, tzinfo=UTC)   # Wed 12:00 Sydney
    assert registry.price_ttl(au, 900, open_time) == 900
    closed = dt.datetime(2026, 10, 28, 7, 0, tzinfo=UTC)      # Wed 18:00 Sydney -> opens Thu 10:00 (16 h)
    assert registry.price_ttl(au, 900, closed) == 16 * 3600
    weekend = dt.datetime(2026, 10, 31, 1, 0, tzinfo=UTC)     # Sat 12:00 Sydney -> Mon 10:00
    assert registry.price_ttl(au, 900, weekend) == (24 + 22) * 3600


# ---------------------------------------------------------------------- resolution
def test_ticker_resolution():
    assert to_symbol("brk.b", "US") == "BRK-B"
    assert to_symbol("bhp", "AU") == "BHP.AX"
    assert to_symbol("SHEL.L", "AU") == "SHEL.L"
    r = resolve("Commonwealth Bank", "AU", lambda q: [
        {"symbol": "CMWAY", "type": "EQUITY"}, {"symbol": "CBA.AX", "type": "EQUITY"}])
    assert r.symbol == "CBA.AX" and r.how == "name search"  # prefers the user's market
    assert resolve("no such co", "US", lambda q: []).symbol is None
    assert resolve("", "US").symbol is None


def test_minor_units():
    assert normalise_currency("GBp") == ("GBP", 100)
    assert normalise_currency("ZAc") == ("ZAR", 100)
    assert normalise_currency("ILA") == ("ILS", 100)
    assert normalise_currency("AUD") == ("AUD", 1)


# ---------------------------------------------------------------------- Yahoo adapter
def make_source(tickers, clock=None, cfg=None):
    from app.config import load_config
    fy = FakeYahoo(tickers)
    return YahooSource(Cache(Database(), clock) if clock else Cache(Database()), cfg or load_config(),
                       ticker_factory=fy, search_fn=lambda q: [], clock=clock), fy


def test_yahoo_normalisation_and_provenance():
    src, _ = make_source({"ACME": us_company()})
    co = src.company("ACME")
    assert co.price.value == 50.0 and co.price.prov.url.endswith("/ACME")
    rev = co.s("revenue")
    assert list(rev) == ["2025-06-30", "2024-06-30", "2023-06-30"]
    assert rev["2025-06-30"].prov.field == "income: Total Revenue"
    assert co.s("fcf")["2025-06-30"].value == 180e6  # derived OCF + capex
    assert co.s("fcf")["2025-06-30"].prov.formula == "operating cash flow + capex"
    assert co.forward_eps.value == pytest.approx(50 / 20)
    assert co.volatility_1y.ok and co.return_6m.ok
    assert all(s.ok for s in co.sources)


def test_gbp_pricing_and_fx_conversion():
    src, _ = make_source({"SHEL.L": gbp_company(), "USDGBP=X": FakeTicker("USDGBP=X", fx_rate=0.8)})
    co = src.company("SHEL.L")
    assert co.currency == "GBP" and co.price.value == 25.0 and "minor units" in co.price.prov.note
    assert co.fin_currency == "USD" and co.fx.value == 0.8
    assert co.s("revenue")["2025-06-30"].value == pytest.approx(300e9 * 0.8)
    assert "USD→GBP 0.8" in co.s("revenue")["2025-06-30"].prov.fx
    assert co.s("shares")["2025-06-30"].value == 6e9  # counts are never converted
    assert co.high_52w.value == pytest.approx(26.51)


def test_missing_fx_blocks():
    src, _ = make_source({"SHEL.L": gbp_company()})  # no FX ticker registered
    co = src.company("SHEL.L")
    assert not co.fx.ok
    from app.qa.gates import gate1
    g = gate1(co, None)
    assert g.blocked and any(i.code == "missing_fx" for i in g.issues)


def test_statements_cached_and_refreshed_on_new_fiscal_year():
    clock = Clock(dt.datetime(2026, 10, 28, 1, tzinfo=UTC))
    t = us_company()
    src, fy = make_source({"ACME": t}, clock)
    src.company("ACME")
    n = len(fy.requested)
    src.company("ACME")
    assert len(fy.requested) == n  # everything cached
    clock.t += dt.timedelta(days=2)  # quote cache expired, statements (7 days) not
    t._info["lastFiscalYearEnd"] = 1782777600  # 2026-06-30: newer than cached statements
    co = src.company("ACME")
    stmt_status = next(s for s in co.sources if "statements" in s.name)
    assert not stmt_status.from_cache


def test_failed_source_degrades_gracefully():
    t = us_company()
    t.fail = True
    src, _ = make_source({"ACME": t})
    co = src.company("ACME")
    assert not co.price.ok
    from app.qa.gates import gate1
    g = gate1(co, None)
    assert g.blocked and any(i.code == "source_failed" for i in g.issues)


def test_peer_multiples():
    t = FakeTicker("PEER", info={"currentPrice": 10, "currency": "USD", "trailingPE": 25, "forwardPE": 20,
                                 "priceToBook": 4, "enterpriseToEbitda": 15, "priceToSalesTrailing12Months": 5,
                                 "grossMargins": 0.5, "marketCap": 1e9, "freeCashflow": 5e7})
    src, _ = make_source({"PEER": t})
    p = src.peer("PEER")
    assert p.ok and p.multiples["pgp"].value == 10 and p.multiples["pfcf"].value == 20
    assert not src.peer("NOPE").ok


# ---------------------------------------------------------------------- EDGAR
def test_edgar_fact_extraction():
    f = acme_facts()
    rev = annual_facts(f, "us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax", "USD", True)
    assert set(rev) == {"2025-06-30", "2024-06-30", "2023-06-30"}  # the 10-Q quarter is excluded
    assert concept_values(f, "shares")["2025-06-30"]["value"] == 100e6
    assert debt_values(f)["2025-06-30"]["value"] == 250e6


def test_reconcile_edgar_wins_on_mismatch():
    src, _ = make_source({"ACME": us_company()})
    co = src.company("ACME")
    rep = reconcile_us(co, acme_facts(revenue_2025=1100e6), "2026-10-29T00:00:00+00:00", "https://sec", 0.02, 10)
    assert rep.status == "done"
    mism = {(i.concept, i.period) for i in rep.mismatches}
    assert ("revenue", "2025-06-30") in mism
    assert co.s("revenue")["2025-06-30"].value == 1100e6
    assert co.s("revenue")["2025-06-30"].prov.source == "SEC EDGAR companyfacts"
    assert "replaces Yahoo" in co.s("revenue")["2025-06-30"].prov.note
    # debt compared ex leases: Yahoo 300 − 50 lease = 250 = EDGAR -> match
    debt = [i for i in rep.items if i.concept == "debt" and i.period == "2025-06-30"][0]
    assert debt.status == "match"
    assert 0 < rep.mismatch_rate < 1


def test_reconcile_skips_non_usd():
    src, _ = make_source({"SHEL.L": gbp_company(), "USDGBP=X": FakeTicker("USDGBP=X", fx_rate=0.8)})
    co = src.company("SHEL.L")
    assert reconcile_us(co, acme_facts(), "", "", 0.02, 10).status == "skipped"


@respx.mock
def test_edgar_http_user_agent_retries_and_pipeline(cfg):
    route_t = respx.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    route_f = respx.get(FACTS_URL.format(cik=1234)).mock(side_effect=[
        httpx.Response(503), httpx.Response(200, json=acme_facts(revenue_2025=1100e6))])
    db = Database()
    edgar = EdgarSource(Cache(db), cfg, "StockCheck test test@example.com", sleep=lambda s: None)
    src, _ = make_source({"ACME": us_company()})
    f = fetch("ACME", [], src, edgar, cfg)
    assert route_t.called and route_f.call_count == 2
    assert route_t.calls[0].request.headers["User-Agent"] == "StockCheck test test@example.com"
    assert f.recon.status == "done" and f.recon.mismatches
    a = analyse(f, None, cfg)
    assert any(i.code == "reconcile_mismatch" for i in a.gate1.issues)
    assert a.qa_confidence == "Medium" and not a.gate1.blocked


def test_edgar_not_configured_is_flagged(cfg):
    src, _ = make_source({"ACME": us_company()})
    f = fetch("ACME", [], src, EdgarSource(Cache(Database()), cfg, None), cfg)
    assert f.recon.status == "skipped" and "SEC_USER_AGENT" in f.recon.reason


def test_secrets_not_in_provenance_or_cache(cfg, monkeypatch):
    with respx.mock:
        respx.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
        respx.get(FACTS_URL.format(cik=1234)).mock(return_value=httpx.Response(200, json=acme_facts()))
        db = Database()
        secret = "Secret Person secret@example.com"
        edgar = EdgarSource(Cache(db), cfg, secret)
        src, _ = make_source({"ACME": us_company()})
        a = analyse(fetch("ACME", [], src, edgar, cfg), None, cfg)
    dump = " ".join(str(r["payload_json"]) for r in db.query("SELECT payload_json FROM cache"))
    assert "secret@example.com" not in dump
    assert all("secret@example.com" not in str(f.prov) for f in a.provenance())
