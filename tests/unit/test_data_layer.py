from datetime import datetime, timezone

import pandas as pd
import pytest

from app.config import load, merge
from app.data import yahoo
from app.data.provenance import number
from app.data.registry import major_currency, market_of, markets, quote_ttl, to_symbol
from app.data.service import DataService, _split
from app.data.yahoo import NotFound, YahooProvider
from app.ui.fmt import growth_label, money


# ---------------------------------------------------------------- config and registry
def test_user_config_is_merged(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text("[mos]\nbase = 0.2\n[markets.AU]\nrf = 0.05\n")
    cfg = load(f)
    assert cfg["mos"]["base"] == 0.2 and cfg["mos"]["max"] == 0.40
    assert markets(cfg)["AU"].rf == 0.05 and markets(cfg)["AU"].suffix == ".AX"


def test_a_market_needs_only_a_registry_entry(cfg):
    new = {"name": "New Zealand", "suffix": ".NZ", "currency": "NZD", "tz": "Pacific/Auckland"}
    cfg = merge(cfg, {"markets": {"NZ": {**cfg["markets"]["AU"], **new}}})
    assert market_of("AIR.NZ", cfg).key == "NZ" and to_symbol("air", markets(cfg)["NZ"], cfg) == "AIR.NZ"


@pytest.mark.parametrize("raw, market, want", [
    ("brk.b", "US", "BRK-B"), (" bhp ", "AU", "BHP.AX"), ("BHP.AX", "US", "BHP.AX"), ("7203", "JP", "7203.T"),
    ("NOVO-B", "DK", "NOVO-B.CO"), ("", "US", ""), ("M&M", "IN_NSE", "M&M.NS"), ("AAPL?x=1", "US", ""), ("<b>", "US", "")])
def test_to_symbol(raw, market, want):
    assert to_symbol(raw, markets()[market]) == want


def test_price_ttl():
    us = markets()["US"]
    at = lambda *a: datetime(*a, tzinfo=timezone.utc)
    assert quote_ttl(us, at(2026, 3, 4, 17), 900) == 900                       # Wednesday noon in New York
    assert quote_ttl(us, at(2026, 3, 4, 22), 900) == 16.5 * 3600               # after close, to 14:30 UTC next day
    assert quote_ttl(us, at(2026, 3, 7, 14, 30), 900) == 47 * 3600             # Saturday to Monday, clocks go forward
    assert quote_ttl(us, at(2026, 3, 4, 14, 29, 50), 900) == 900               # never below the minimum


def test_a_delayed_quote_after_the_close_is_refetched_soon():
    au = markets()["AU"]
    now = datetime(2026, 3, 4, 5, 11, tzinfo=timezone.utc)                    # 16:11 in Sydney, close is 16:10
    assert quote_ttl(au, now, 900, now.timestamp() - 1200) == 900
    assert quote_ttl(au, now, 900, now.timestamp() - 30) > 17 * 3600


# ---------------------------------------------------------------- cache
def test_cache_expiry_force_and_stale_fallback(cache, clock):
    calls = []
    load_ = lambda: calls.append(1) or len(calls)
    assert [cache.fetch("k", 100, load_).payload for _ in range(2)] == [1, 1]
    clock.now += 101
    assert cache.fetch("k", 100, load_).payload == 2
    assert cache.fetch("k", 100, load_, force=True).payload == 3

    def down():
        raise ConnectionError("down")
    clock.now += 101
    got = cache.fetch("k", 100, down)
    assert (got.payload, got.status) == (3, "stale") and "could not be reached" in got.error
    with pytest.raises(ConnectionError):
        cache.fetch("other", 100, down)


# ---------------------------------------------------------------- service
def test_second_run_uses_the_cache(service, provider):
    service.company("MATR")
    n = len(provider.calls)
    c = service.company("MATR")
    assert len(provider.calls) == n and {s.status for s in c.sources} == {"cached", "not set up"}


def test_new_fiscal_year_refreshes_statements(service, provider, clock):
    service.company("MATR")
    clock.now += 86400
    provider.companies["MATR"]["info"]["lastFiscalYearEnd"] = datetime(2026, 12, 31, tzinfo=timezone.utc).timestamp()
    service.company("MATR")
    assert sum(c[0] == "statements" for c in provider.calls) == 2


def test_offline_uses_stale_data_and_says_so(run, provider, clock):
    run("MATR")
    clock.now += 30 * 86400
    provider.fail = {"info", "statements", "forward_eps"}
    a = run("MATR")
    assert a.decision.label == "Watch" and "refreshed" in a.decision.reason and a.confidence == "Medium"
    assert sum(g.status == "warn" and "Freshness" in g.check for g in a.gate) == 3


@pytest.mark.parametrize("down, label", [("forward_eps", "Buy"), ("statements", "Blocked")])
def test_one_source_down_does_not_crash(run, provider, down, label):
    provider.fail = {down}
    a = run("MATR")
    assert a.decision.label == label and any(s.status == "failed" for s in a.company.sources)


def test_missing_exchange_rate_blocks(run, provider):
    provider.fail = {"fx"}
    a = run("MINE.AX")
    assert a.decision.label == "Blocked" and "exchange rate" in " ".join(a.decision.detail)
    assert not a.company.series["revenue"] and a.company.series["shares"]


def test_unknown_ticker_and_bad_peer(service):
    with pytest.raises(NotFound):
        service.company("NOPE")
    good, bad = service.peers(["PEERA", "NOPE"])
    assert good.multiples["pe"].value == pytest.approx(20) and bad.error == "not found"


def test_pence_become_pounds(service):
    c = service.company("PENC.L")
    assert (c.currency, c.fact("price").value) == ("GBP", 15.0) and "divided by 100" in c.fact("price").fx
    assert c.series["revenue"]["2025-12-31"].value == 1080e6


def test_consensus_currency_is_never_guessed(service, provider):
    mine = provider.companies["MINE.AX"]
    mine["forward"] = {"eps": 2.0, "currency": "USD"}
    f = service.company("MINE.AX").fact("forward_eps")
    assert f.value == pytest.approx(3.0) and "USD to AUD" in f.fx
    provider.companies["PENC.L"]["info"]["forwardEps"] = 1.6
    assert "not stated" in service.company("PENC.L").fact("forward_eps").reason


def test_fcf_is_derived_when_the_row_is_missing(service, provider):
    del provider.companies["MATR"]["statements"]["cashflow"]["Free Cash Flow"]
    f = service.company("MATR").series["fcf"]["2025-12-31"]
    assert f.value == 160e6 and "capex" in f.formula


def test_direct_cash_flow_statements(service, provider):
    """ASX companies often have no "Operating Cash Flow" or "Depreciation" row."""
    st = provider.companies["MATR"]["statements"]
    st["cashflow"]["Cash Flowsfromusedin Operating Activities Direct"] = st["cashflow"].pop("Operating Cash Flow")
    st["income"]["Reconciled Depreciation"] = st["cashflow"].pop("Depreciation And Amortization")
    c = service.company("MATR")
    assert c.series["ocf"]["2025-12-31"].value == 200e6 and c.series["da"]["2025-12-31"].value == 44e6
    assert c.series["da"]["2025-12-31"].url.endswith("financials")


def test_row_reaching_the_newest_year_is_used_without_merging(service, provider):
    inc = provider.companies["MATR"]["statements"]["income"]
    inc["Operating Revenue"] = {"2025-12-31": 1070e6, "2024-12-31": 1040e6}
    del inc["Total Revenue"]["2025-12-31"]
    revenue = service.company("MATR").series["revenue"]
    assert {p: f.value for p, f in revenue.items()} == {"2025-12-31": 1070e6, "2024-12-31": 1040e6}


def test_near_empty_oldest_year_is_not_read_as_zero(service, provider):
    """Yahoo returns a fifth year holding only a few cells. Nothing may be inferred from it."""
    st = provider.companies["MATR"]["statements"]
    st["balance"]["Treasury Shares Number"] = {"2021-12-31": 5e6}
    st["cashflow"]["Repayment Of Debt"] = {"2021-12-31": -5e6}
    c = service.company("MATR")
    assert all("2021-12-31" not in c.series[k] for k in ("debt", "dividends", "buybacks"))


def test_peer_priced_in_pence(service, provider):
    provider.companies["PENC.L"]["info"].update(netIncomeToCommon=100e6)
    peer, = service.peers(["PENC.L"])
    assert peer.multiples["pe"].value == pytest.approx(15)                    # 1500p = 15 pounds x 100m / 100m


def test_peer_multiples_show_their_inputs(service):
    peer, = service.peers(["PEERA"])
    pe = dict(peer.multiples["pe"].inputs)
    assert pe["market cap"].value == 2000e6 and pe["trailing net income"].field == "netIncomeToCommon"
    assert dict(pe["market cap"].inputs)["price"].value == 20


def test_share_count_falls_back_to_the_balance_sheet(run, provider):
    for k in ("MATR", "PEERA"):
        del provider.companies[k]["info"]["impliedSharesOutstanding"]
    a = run("MATR", ["PEERA"])
    f = a.company.fact("shares")
    assert f.value == 100e6 and "2025-12-31" in f.estimate and a.decision.label == "Buy"
    assert a.peers[0].multiples["pe"].value == pytest.approx(20)
    assert a.confidence == "Medium" and any("Share count" in n for n in a.notes)


def test_unknown_price_currency_blocks(run, provider):
    info = provider.companies["PENC.L"]["info"]
    del info["currency"], info["financialCurrency"]
    a = run("PENC.L")
    assert a.decision.label == "Blocked" and "currency" in a.decision.detail[0]


def test_missing_industry_is_flagged(run, provider):
    assert not any(g.check == "Industry" for g in run("HYPR").gate)
    provider.companies["MATR"]["info"].pop("industry")
    a = run("MATR")
    assert any(g.check == "Industry" and g.status == "warn" for g in a.gate) and a.confidence == "Medium"


def test_missing_year_is_flagged(run, provider):
    for statement in provider.companies["MATR"]["statements"].values():
        for row in statement.values():
            row.pop("2024-12-31", None)
    a = run("MATR")
    warning, = (g for g in a.gate if g.check == "Gap in the years")
    assert "2023-12-31 and 2025-12-31" in warning.detail and any("yearly average" in n for n in a.notes)
    assert growth_label(a.metrics["revenue_yoy"].period) == "Yearly growth, last 2 years"
    assert growth_label("2024-06-30 to 2025-06-30") == "Latest year's growth" == growth_label("")


def test_peer_equity_is_converted(service, provider):
    provider.companies["MINE.AX"]["info"]["netIncomeToCommon"] = 170e6
    peer, = service.peers(["MINE.AX"])
    assert peer.multiples["pb"].value == pytest.approx(1200 / (1500 * 1.5))
    assert peer.multiples["pe"].value == pytest.approx(1200 / (170 * 1.5))


def test_funds_are_blocked(run, provider):
    provider.companies["MATR"]["info"]["quoteType"] = "ETF"
    assert "ETF" in run("MATR").decision.detail[0]


def test_all_share_classes_are_counted(service, provider):
    provider.companies["MATR"]["info"]["sharesOutstanding"] = 60e6
    assert service.company("MATR").fact("shares").value == 100e6


def test_search(service):
    assert [r["symbol"] for r in service.search("matr")] == ["MATR"]


def test_split_factor():
    day = datetime(2026, 1, 5, tzinfo=timezone.utc).timestamp()
    assert _split({"lastSplitFactor": "10:1", "lastSplitDate": day}) == ("2026-01-05", 10)
    assert _split({}) is None and _split({"lastSplitFactor": "x", "lastSplitDate": day}) is None


# ---------------------------------------------------------------- Yahoo adapter, with yfinance replaced
class FakeTicker:
    info = {"quoteType": "EQUITY", "currentPrice": 10.0, "currency": "USD", "secretField": "dropped"}
    income_stmt = pd.DataFrame({pd.Timestamp("2024-12-31"): [1.0, float("nan")], pd.Timestamp("2025-12-31"): [2.0, 3.0]},
                               index=["Total Revenue", "Gross Profit"])
    balance_sheet = cashflow = pd.DataFrame()
    earnings_estimate = pd.DataFrame({"avg": [1.0, 1.2], "numberOfAnalysts": [5, 4], "currency": ["USD", "USD"]}, index=["0y", "+1y"])

    def history(self, **kw):
        return pd.DataFrame({"Close": [1.4, 1.5]}, index=pd.to_datetime(["2026-03-02", "2026-03-03"]))


@pytest.fixture
def yahoo_provider(monkeypatch):
    p = YahooProvider(attempts=3, backoff_s=0)
    ticker = FakeTicker()
    monkeypatch.setattr(YahooProvider, "_ticker", staticmethod(lambda symbol: ticker))
    return p, ticker


def test_yahoo_shapes(yahoo_provider):
    p, _ = yahoo_provider
    assert p.info("X") == {"quoteType": "EQUITY", "currentPrice": 10.0, "currency": "USD"}
    assert p.statements("X")["income"] == {"Total Revenue": {"2025-12-31": 2.0, "2024-12-31": 1.0}, "Gross Profit": {"2025-12-31": 3.0}}
    assert p.forward_eps("X") == {"eps": 1.2, "currency": "USD", "analysts": 4.0}
    assert p.fx("USD", "AUD")["rate"] == 1.5


def test_yahoo_empty_answers_are_errors(yahoo_provider):
    p, t = yahoo_provider
    t.info, t.income_stmt, t.history = {}, pd.DataFrame(), lambda **kw: pd.DataFrame()
    with pytest.raises(NotFound):
        p.info("X")
    with pytest.raises(ValueError):
        p.statements("X")


def test_yahoo_retries(yahoo_provider):
    p, _ = yahoo_provider
    tries = []

    def flaky():
        tries.append(1)
        if len(tries) < 3:
            raise ConnectionError
        return "ok"
    assert p._retry(flaky) == "ok" and len(tries) == 3


def test_number():
    assert [number(x) for x in ("1.5", None, float("nan"), float("inf"), "x", True)] == [1.5, None, None, None, None, None]


def test_only_the_adapter_imports_yfinance():
    from app.config import ROOT
    users = [f.name for f in (ROOT / "app").rglob("*.py") if "import yfinance" in f.read_text()]
    assert users == [yahoo.__file__.rsplit("/", 1)[-1]]


@pytest.mark.parametrize("value, text", [
    (0.0042, "0.0042 AUD"), (-0.1, "-0.1000 AUD"), (0, "0.00 AUD"), (1, "1.00 AUD"), (1234.5, "1,234.50 AUD"), (None, "not available")])
def test_small_per_share_values_keep_their_digits(value, text):
    assert money(value, "AUD") == text


HOSTILE = "![x](https://evil.example/a.png)"


@pytest.mark.parametrize("raw, want", [
    ("USD", ("USD", 1)), ("GBp", ("GBP", 100)), ("GBX", ("GBP", 100)), ("ZAc", ("ZAR", 100)), ("ILA", ("ILS", 100)),
    (HOSTILE, ("", 1)), ("US$", ("", 1)), ("USDX", ("", 1)), ("USD\n", ("", 1)), ("", ("", 1)), (None, ("", 1)), (5, ("", 1))])
def test_only_currency_codes_are_accepted(raw, want):
    assert major_currency(raw) == want


def test_hostile_currency_never_reaches_the_analysis(run, provider):
    provider.companies["MATR"]["info"]["currency"] = HOSTILE
    provider.companies["PEERA"]["info"]["financialCurrency"] = HOSTILE
    provider.companies["HYPR"]["forward"] = {"eps": 1.0, "currency": HOSTILE}
    blocked = run("MATR", ["PEERA"])
    assert blocked.decision.label == "Blocked" and "currency" in blocked.decision.detail[0]
    for a in (blocked, run("HYPR")):
        assert "evil.example" not in repr(a)


def test_peer_without_a_currency_is_left_out(service, provider):
    del provider.companies["PEERA"]["info"]["currency"]
    peer, = service.peers(["PEERA"])
    assert "currency" in peer.error and not peer.multiples


@pytest.mark.parametrize("stated, assumed", [("USD", False), (None, True), ("!bad!", True)])
def test_an_assumed_reporting_currency_is_labelled(run, provider, stated, assumed):
    provider.companies["MATR"]["info"]["financialCurrency"] = stated
    assert any(s.name == "Reporting currency" and s.status == "assumed" for s in run("MATR").company.sources) is assumed
