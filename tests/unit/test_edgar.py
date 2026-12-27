import httpx
import pytest
import respx

from app.core.analysis import analyse
from app.data.edgar import FACTS_URL, TICKERS_URL, EdgarClient, extract
from app.data.service import DataService
from tests.fixtures.companies import NOW

CIK = 1234


def entry(end, val, *, start=None, form="10-K", filed="2026-02-01", accn="0001-26-000001"):
    e = {"end": end, "val": val, "form": form, "filed": filed, "accn": accn}
    return {**e, "start": start} if start else e


def raw(revenue=1080e6, ni=150e6, ocf=200e6, debt=200e6, shares=100e6, shares_end="2026-01-31"):
    year = dict(start="2025-01-01")
    usd = lambda *e: {"units": {"USD": list(e)}}
    return {"facts": {
        "us-gaap": {
            "Revenues": usd(entry("2025-12-31", revenue, **year), entry("2025-12-31", 270e6, start="2025-10-01")),
            "NetIncomeLoss": usd(entry("2025-12-31", ni, **year)),
            "NetCashProvidedByUsedInOperatingActivities": usd(entry("2025-12-31", ocf, **year)),
            "LongTermDebtNoncurrent": usd(entry("2025-12-31", debt - 20e6)),
            "LongTermDebtCurrent": usd(entry("2025-12-31", 20e6))},
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [entry(shares_end, shares)]}}}}}


@pytest.fixture
def analysis(cache, provider, cfg):
    def go(facts, symbol="MATR"):
        client = EdgarClient("Test test@example.com", backoff_s=0)
        service = DataService(cache, provider, client, cfg)
        with respx.mock:
            tickers = respx.get(TICKERS_URL).respond(json={"0": {"cik_str": CIK, "ticker": "MATR"}, "1": {"cik_str": CIK, "ticker": "BANK"}})
            respx.get(FACTS_URL.format(cik=CIK)).respond(json=facts)
            c = service.company(symbol)
            assert tickers.calls[0].request.headers["User-Agent"] == "Test test@example.com"
        return analyse(c, cfg=cfg, today=NOW.date())
    return go


def status(a):
    return {r.concept: r.status for r in a.company.recon}


def test_agreement(analysis):
    a = analysis(raw())
    assert status(a) == dict.fromkeys(["revenue", "net_income_total", "ocf", "debt", "shares"], "match")
    assert a.confidence == "High"


def test_tolerance_is_two_percent(analysis):
    assert status(analysis(raw(revenue=1080e6 / 1.0199)))["revenue"] == "match"


def test_edgar_wins_and_flows_through(analysis):
    a = analysis(raw(revenue=1000e6, ni=120e6, ocf=180e6))
    assert {k for k, s in status(a).items() if s == "replaced"} == {"revenue", "net_income_total", "ocf"}
    assert a.metrics.v("revenue") == 1000e6 and a.metrics["revenue"].source == "SEC EDGAR"
    assert a.metrics.v("net_income") == 120e6
    assert a.metrics.v("fcf") == 140e6                      # recalculated: 180 - 40
    assert a.confidence == "Medium" and a.decision.label != "Blocked"


def test_preferred_dividends_are_kept(analysis, provider):
    provider.companies["MATR"]["statements"]["income"]["Net Income Common Stockholders"]["2025-12-31"] = 145e6
    a = analysis(raw(ni=120e6))
    assert a.metrics.v("net_income") == 115e6


def test_debt_is_compared_without_leases(analysis, provider):
    provider.companies["MATR"]["statements"]["balance"]["Capital Lease Obligations"] = {"2025-12-31": 50e6}
    assert status(analysis(raw(debt=150e6)))["debt"] == "match"


def test_debt_replacement_adds_leases_back(analysis, provider):
    provider.companies["MATR"]["statements"]["balance"]["Capital Lease Obligations"] = {"2025-12-31": 50e6}
    a = analysis(raw(debt=170e6))
    assert status(a)["debt"] == "replaced" and a.metrics.v("debt") == 220e6


def test_large_debt_gap_keeps_yahoo_and_warns(analysis):
    a = analysis(raw(debt=100e6))
    assert status(a)["debt"] == "unresolved" and a.metrics.v("debt") == 200e6 and a.confidence == "Medium"


@pytest.mark.parametrize("shares, want, label", [(95e6, "replaced", None), (60e6, "blocked", "Blocked")])
def test_share_count(analysis, shares, want, label):
    a = analysis(raw(shares=shares))
    assert status(a)["shares"] == want
    if label:
        assert a.decision.label == label
    else:
        assert a.metrics.v("shares") == shares


def test_split_after_the_filing_is_allowed_for(analysis, provider):
    from datetime import datetime, timezone
    provider.companies["MATR"]["info"].update(lastSplitFactor="4:1", lastSplitDate=datetime(2026, 2, 20, tzinfo=timezone.utc).timestamp())
    assert status(analysis(raw(shares=25e6)))["shares"] == "match"


def test_old_share_count_is_ignored(analysis):
    assert "shares" not in status(analysis(raw(shares=1, shares_end="2019-01-31")))


def test_banks_skip_revenue_and_debt(analysis):
    assert set(status(analysis(raw(ni=300e6), "BANK"))) == {"net_income_total", "ocf", "shares"}


def test_latest_filing_wins_and_only_annual_10k_counts():
    r = raw()
    tag = r["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    tag += [entry("2025-12-31", 1.0, start="2025-01-01", form="8-K", filed="2026-05-01"),
            entry("2025-12-31", 1085e6, start="2025-01-01", form="10-K/A", filed="2026-04-01")]
    assert extract(r, CIK)["revenue"] == {"2025-12-31": {"value": 1085e6, "field": "Revenues",
                                          "url": "https://www.sec.gov/Archives/edgar/data/1234/000126000001/"}}


def test_quarters_inside_a_10k_are_ignored():
    r = raw()
    tag = r["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    tag.append(entry("2025-12-31", 270e6, start="2025-10-01", filed="2026-03-01"))      # filed later, still a quarter
    assert extract(r, CIK)["revenue"]["2025-12-31"]["value"] == 1080e6


@respx.mock
def test_retry_then_give_up():
    route = respx.get(TICKERS_URL).mock(side_effect=[httpx.Response(503), httpx.Response(200, json={})])
    client = EdgarClient("x", backoff_s=0)
    assert client.ticker_map() == {} and route.call_count == 2
    respx.get(TICKERS_URL).respond(429)
    with pytest.raises(httpx.HTTPStatusError):
        client.ticker_map()


def test_needs_a_user_agent():
    with pytest.raises(ValueError):
        EdgarClient("")
