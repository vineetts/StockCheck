"""Trade-history performance (§19): import, engine golden values, periods, breakdowns, what-ifs."""
import datetime as dt

import pytest

from app.core import performance as P
from app.core.whatif import run_whatif, scenarios
from app.data.cache import Cache
from app.data.history import HistorySource
from app.data.trades import TEMPLATE_CSV, Trade, dedupe, detect_mapping, parse_trades, read_csv
from app.store.db import Database
from app.store.trades import TradeStore, WhatIf, WhatIfStore
from tests.fixtures.fake_history import Factory, standard_tickers

TODAY = dt.date(2024, 12, 31)


def mh_for(symbols, cfg, start="2024-01-02"):
    src = HistorySource(Cache(Database()), cfg, ticker_factory=Factory(standard_tickers()))
    return src.fetch_all(symbols, start, "AUD")


def T(sym, d, side, units, price, brok=0.0, ccy="AUD", fx=None):
    return Trade(sym, d, side, units, price, brok, ccy, fx)


# ---------------------------------------------------------------------- import
def test_template_parses():
    df = read_csv(TEMPLATE_CSV)
    m = detect_mapping(list(df.columns))
    assert m["date"] == "date" and m["units"] == "units" and m["fx_rate"] == "fx_rate"
    r = parse_trades(df, m)
    assert not r.errors and len(r.trades) == 3
    assert r.trades[0].symbol == "BHP.AX" and r.trades[1].symbol == "AAPL" and r.trades[1].fx_rate == 1.379
    assert r.trades[2].side == "SELL" and r.trades[0].brokerage == 9.5


def test_broker_style_file_with_title_line_and_day_first_dates():
    csv = ("Confirmations report,,,,,\n"
           "Trade Date,Code,Buy/Sell,Quantity,Average Price,Brokerage\n"
           "16/08/2021,CBA,Buy,\"1,000\",$101.20,$19.95\n"
           "02/03/2022,CBA,Sell,400,$105.00,$19.95\n"
           "05/03/2022,CBA,Dividend,,,\n")
    df = read_csv(csv)
    m = detect_mapping(list(df.columns))
    assert (m["date"], m["ticker"], m["side"], m["units"], m["price"], m["brokerage"]) == (
        "Trade Date", "Code", "Buy/Sell", "Quantity", "Average Price", "Brokerage")
    r = parse_trades(df, m, default_market="AU", dayfirst=True)
    assert not r.errors, r.errors
    assert [t.trade_date for t in r.trades] == ["2021-08-16", "2022-03-02"]
    assert r.trades[0].units == 1000 and r.trades[0].price == 101.2 and r.trades[0].symbol == "CBA.AX"
    assert any("non-trade" in w for w in r.warnings)


def test_signed_quantities_and_exchange_names():
    csv = ("Symbol,Date/Time,Quantity,T. Price,Comm/Fee,Currency,Exchange\n"
           "MSFT,\"2022-03-02, 10:15:00\",10,300.5,-1.0,USD,NASDAQ\n"
           "MSFT,\"2023-03-02, 10:15:00\",-4,250,-1.0,USD,NASDAQ\n")
    df = read_csv(csv)
    r = parse_trades(df, detect_mapping(list(df.columns)), default_market="AU")
    assert not r.errors, r.errors
    assert [(t.side, t.units, t.symbol, t.currency) for t in r.trades] == [
        ("BUY", 10, "MSFT", "USD"), ("SELL", 4, "MSFT", "USD")]
    assert r.trades[0].brokerage == 1.0


def test_bad_rows_reported_with_line_numbers():
    csv = "date,ticker,side,units,price\nnot-a-date,BHP,buy,10,40\n2022-01-01,,buy,10,40\n2022-01-01,BHP,hold,10,40\n"
    df = read_csv(csv)
    r = parse_trades(df, detect_mapping(list(df.columns)))
    assert [e.line for e in r.errors] == [2, 3]
    assert "date" in r.errors[0].message and "ticker" in r.errors[1].message
    assert any("line 4" in w for w in r.warnings)  # 'hold' is not a trade: skipped and reported
    r = parse_trades(df, {"date": "date"})
    assert r.errors and "map these columns" in r.errors[0].message


def test_oversell_is_flagged_and_dedupe():
    trades = [T("A.AX", "2024-01-02", "BUY", 10, 1), T("A.AX", "2024-02-01", "SELL", 20, 1)]
    from app.data.trades import check_sequence
    assert check_sequence(trades)
    new, dup = dedupe(trades + [T("A.AX", "2024-01-02", "BUY", 10, 1)], [trades[0]])
    assert dup == 2 and len(new) == 1


def test_trade_and_whatif_store_round_trip():
    db = Database()
    s = TradeStore(db)
    s.add_many([T("A.AX", "2024-01-02", "BUY", 10, 1.5, 9.5)])
    got = s.list()
    assert len(got) == 1 and got[0].brokerage == 9.5 and got[0].id
    s.delete([got[0].id])
    assert s.list() == []
    w = WhatIfStore(db)
    wid = w.add(WhatIf("AAA.AX", "2024-01-02", amount=1000, projection_date="2027-12-31"))
    assert w.list()[0].id == wid and w.list()[0].amount == 1000
    w.delete(wid)
    assert w.list() == []


# ---------------------------------------------------------------------- engine golden values
def test_aud_holding_capital_and_dividends(cfg):
    # buy 100 @ $10 + $10 brokerage = $1,010; $0.50 dividend on 100 units = $50; close $12 at end
    # capital = 1,200 − 1,010 = 190; currency 0; total 240
    mh = mh_for(["AAA.AX"], cfg)
    port = P.build_portfolio([T("AAA.AX", "2024-01-02", "BUY", 100, 10.0, 10.0)], mh, TODAY)
    p = P.performance(port, dt.date(2024, 1, 2), TODAY, cfg=cfg)
    assert round(p.capital, 2) == 190.00 and round(p.dividends, 2) == 50.00 and round(p.currency, 2) == 0
    assert round(p.total, 2) == 240.00 and round(p.value_end, 2) == 1200.00
    assert p.return_pct is not None and not p.annualised and p.return_pct > 0


def test_foreign_holding_currency_gain(cfg):
    # 10 USS @ US$100 at 1.50 = A$1,500; end US$110 at 1.60 = A$1,760
    # capital = (1,100 − 1,000) × 1.60 = 160; currency = 260 − 160 = 100 (= US$1,000 × 0.10)
    mh = mh_for(["USS"], cfg)
    port = P.build_portfolio([T("USS", "2024-01-02", "BUY", 10, 100.0, 0, "USD")], mh, TODAY)
    p = P.performance(port, dt.date(2024, 1, 2), TODAY, cfg=cfg)
    assert round(p.capital, 2) == 160.00 and round(p.currency, 2) == 100.00 and round(p.total, 2) == 260.00


def test_broker_fx_rate_used_for_cost_base(cfg):
    mh = mh_for(["USS"], cfg)
    port = P.build_portfolio([T("USS", "2024-01-02", "BUY", 10, 100.0, 0, "USD", fx=1.40)], mh, TODAY)
    p = P.performance(port, dt.date(2024, 1, 2), TODAY, cfg=cfg)
    assert round(p.buys, 2) == 1400.00 and round(p.currency, 2) == 200.00  # 1,760 − 1,400 − 160


def test_share_split_keeps_value_continuous(cfg):
    # 10 units @ $200 before a 2-for-1 split; Yahoo shows the split-adjusted close of $100 throughout
    mh = mh_for(["SPL.AX"], cfg)
    port = P.build_portfolio([T("SPL.AX", "2024-01-02", "BUY", 10, 200.0),
                              T("SPL.AX", "2024-06-03", "SELL", 15, 100.0)], mh, TODAY)
    assert "SPL.AX" not in port.excluded  # selling 15 post-split units of 20 is valid
    p = P.performance(port, dt.date(2024, 1, 2), TODAY, cfg=cfg)
    assert round(p.value_end, 2) == 500.00 and round(p.total, 2) == 0.00


def test_gbp_pence_converted(cfg):
    mh = mh_for(["GBX.L"], cfg)
    assert mh.histories["GBX.L"].currency == "GBP" and mh.histories["GBX.L"].close[-1] == 6.0
    port = P.build_portfolio([T("GBX.L", "2024-01-02", "BUY", 100, 5.0, 0, "GBP")], mh, TODAY)
    p = P.performance(port, dt.date(2024, 1, 2), TODAY, cfg=cfg)
    assert round(p.capital, 2) == 200.00  # (600 − 500) GBP × 2.0


def test_period_slicing_uses_start_value(cfg):
    # FY2025 (1 Jul 2024 – 30 Jun 2025, capped at today): start value = 100 × $10 = 1,000; end 1,200
    mh = mh_for(["AAA.AX"], cfg)
    port = P.build_portfolio([T("AAA.AX", "2024-01-02", "BUY", 100, 10.0, 10.0)], mh, TODAY)
    s, e = P.fy_bounds(2025)
    p = P.performance(port, s, e, cfg=cfg)
    assert round(p.value_start, 2) == 1000.00 and round(p.capital, 2) == 200.00 and p.dividends == 0
    p24 = P.performance(port, *P.fy_bounds(2024), cfg=cfg)  # FY2024: includes the June dividend
    assert round(p24.dividends, 2) == 50.00 and round(p24.capital, 2) == -10.00  # brokerage


def test_xirr_golden():
    import pandas as pd
    r = P.xirr([(pd.Timestamp("2023-01-01"), -1000.0), (pd.Timestamp("2024-01-01"), 1100.0)])
    assert round(r, 6) == 0.10
    assert P.xirr([(pd.Timestamp("2023-01-01"), 1000.0)]) is None


def test_missing_history_excluded_not_estimated(cfg):
    mh = mh_for(["AAA.AX", "NOPE.AX"], cfg)
    port = P.build_portfolio([T("AAA.AX", "2024-01-02", "BUY", 100, 10.0),
                              T("NOPE.AX", "2024-01-02", "BUY", 5, 3.0)], mh, TODAY)
    assert "NOPE.AX" in port.excluded and "price history" in port.excluded["NOPE.AX"]
    assert list(port.holdings) == ["AAA.AX"]


def test_breakdowns_and_series(cfg):
    mh = mh_for(["AAA.AX", "USS"], cfg)
    port = P.build_portfolio([T("AAA.AX", "2024-01-02", "BUY", 100, 10.0, 10.0),
                              T("USS", "2024-01-02", "BUY", 10, 100.0, 0, "USD")], mh, TODAY)
    total = P.performance(port, dt.date(2024, 1, 2), TODAY, cfg=cfg)
    for by in P.GROUPINGS:
        groups = P.breakdown(port, dt.date(2024, 1, 2), TODAY, by, cfg)
        assert sum(g.total for g in groups) == pytest.approx(total.total)
    regions = {g.label for g in P.breakdown(port, dt.date(2024, 1, 2), TODAY, "region", cfg)}
    assert regions == {"Australia", "United States"}
    sectors = {g.label for g in P.breakdown(port, dt.date(2024, 1, 2), TODAY, "sector", cfg)}
    assert sectors == {"Basic Materials", "Technology"}
    df = P.value_series(port, dt.date(2024, 1, 2), TODAY)
    assert df["value"].iloc[-1] == pytest.approx(1200 + 1760)
    assert df["invested"].iloc[-1] == pytest.approx(1010 + 1500) and df["dividends"].iloc[-1] == pytest.approx(50)


def test_financial_years_and_presets():
    assert P.fy_bounds(2025) == (dt.date(2024, 7, 1), dt.date(2025, 6, 30))
    assert P.fy_bounds(2025, 1) == (dt.date(2025, 1, 1), dt.date(2025, 12, 31))
    assert P.fy_of(dt.date(2024, 7, 1)) == 2025 and P.fy_of(dt.date(2024, 6, 30)) == 2024
    assert P.financial_years(dt.date(2022, 8, 1), dt.date(2024, 12, 31)) == [2025, 2024, 2023]
    assert P.preset("This FY", dt.date(2020, 1, 1), dt.date(2024, 12, 31)) == (dt.date(2024, 7, 1), dt.date(2024, 12, 31))
    assert P.preset("1 year", dt.date(2024, 6, 1), dt.date(2024, 12, 31))[0] == dt.date(2024, 6, 1)


# ---------------------------------------------------------------------- what-ifs
def test_whatif_past_to_today(cfg):
    # A$1,000 into AAA.AX on 2 Jan 2024 at $10 = 100 units; end $12 + $0.50 dividend -> total $250
    mh = mh_for(["AAA.AX"], cfg)
    r = run_whatif(WhatIf("AAA.AX", "2024-01-02", amount=1000), mh, cfg, TODAY)
    assert r.ok and round(r.units, 6) == 100 and round(r.perf.total, 2) == 250.00
    assert not r.scenarios


def test_whatif_with_sale_and_foreign_currency(cfg):
    mh = mh_for(["USS"], cfg)
    r = run_whatif(WhatIf("USS", "2024-01-02", amount=1500, sell_date="2024-08-01"), mh, cfg, TODAY)
    assert r.ok and round(r.units, 6) == 10  # A$1,500 / 1.5 / US$100
    assert round(r.perf.total, 2) == 260.00 and round(r.perf.value_end, 2) == 0


def test_whatif_rejects_future_buy_and_unknown(cfg):
    mh = mh_for(["AAA.AX"], cfg)
    assert not run_whatif(WhatIf("AAA.AX", "2025-06-01", amount=1000), mh, cfg, TODAY).ok
    assert not run_whatif(WhatIf("NOPE.AX", "2024-01-02", amount=1000), mh, cfg, TODAY).ok


def test_whatif_projection_scenarios(cfg):
    mh = mh_for(["AAA.AX"], cfg)
    r = run_whatif(WhatIf("AAA.AX", "2024-01-02", amount=1000, projection_date="2026-12-31"), mh, cfg, TODAY)
    names = {s.name: s for s in r.scenarios}
    base = names["Base"]
    # base = CAPM: AU rf 4.4% + β 1.0 × ERP 5.5% = 9.9% a year on today's value 1,200 for 2 years
    years = (dt.date(2026, 12, 31) - TODAY).days / 365
    assert base.annual_return == pytest.approx(0.099)
    assert base.end_value == pytest.approx(1200 * 1.099 ** years)
    if "Bear" in names:
        assert names["Bear"].end_value < base.end_value < names["Bull"].end_value
    assert any("not forecasts" in a for a in r.assumptions)


def test_scenario_overrides_and_quantiles(cfg):
    s = scenarios(1000, dt.date(2025, 1, 1), dt.date(2026, 1, 1), 0.10, 0.20, cfg,
                  {"bear": -0.2, "base": None, "bull": None})
    d = {x.name: x for x in s}
    assert d["Bear"].end_value == pytest.approx(800) and d["Base"].end_value == pytest.approx(1100)
    # bull = base × exp(1.2816 × 20% × √1)
    assert d["Bull"].end_value == pytest.approx(1100 * 2.718281828 ** (1.2815516 * 0.2), rel=1e-6)
