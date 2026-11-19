"""Synthetic fixture companies (SPEC §14.1.3). Built directly as CompanyData so core tests do not
depend on the yfinance adapter; adapter normalisation is tested separately with fake tickers."""
from __future__ import annotations

from app.data import registry
from app.data.company import CompanyData, PeerData, SourceStatus, derive_fcf
from app.data.provenance import YAHOO, fig, na
from app.pipeline import Fetched

FETCHED_AT = "2026-10-29T00:00:00+00:00"
PERIODS = ["2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"]


def series(concept, vals, unit="USD", periods=None):
    periods = periods or PERIODS
    return {p: fig(v, YAHOO, f"fixture: {concept}", unit=unit, label=concept, period=p, as_of=p,
                   fetched_at=FETCHED_AT)
            for p, v in zip(periods, vals) if v is not None}


def make_company(symbol="TEST", *, price=100.0, shares=1e9, currency="USD", fin_currency=None,
                 sector="Technology", industry="Software—Application", beta=1.2, insider=0.05,
                 forward_eps=None, high_52w=None, return_6m=0.05, return_12m=0.10, vol=0.25,
                 rows=None, periods=None, fx=1.0, sources=None, ebitda_ttm=None) -> CompanyData:
    rows = rows or {}
    market = registry.market_for_symbol(symbol)
    ccy = currency
    stmts = {}
    for concept, vals in rows.items():
        stmts[concept] = series(concept, vals, "shares" if concept == "shares" else ccy, periods)
    derive_fcf(stmts, ccy)

    def q(v, label, unit=""):
        return fig(v, YAHOO, label, unit=unit, label=label, as_of=FETCHED_AT, fetched_at=FETCHED_AT)

    return CompanyData(
        symbol=symbol, market_key=market.key, name=f"{symbol} Fixture Ltd", currency=ccy,
        fin_currency=fin_currency or ccy, price=q(price, "Price", ccy), shares=q(shares, "Shares outstanding", "shares"),
        fx=q(fx, "FX", "rate"), beta=q(beta, "Beta", "x"), insider_pct=q(insider, "Insider ownership", "pct"),
        forward_eps=q(forward_eps, "Forward EPS (consensus)", ccy) if forward_eps is not None else
        na("Forward EPS (consensus)", "no consensus", unit=ccy),
        high_52w=q(high_52w if high_52w is not None else price * 1.1, "52-week high", ccy),
        return_6m=q(return_6m, "6-month return", "pct"), return_12m=q(return_12m, "12-month return", "pct"),
        volatility_1y=q(vol, "volatility", "pct"),
        ebitda_ttm=q(ebitda_ttm, "EBITDA (TTM)", ccy) if ebitda_ttm is not None else na("EBITDA (TTM)", "n/a"),
        statements=stmts, sector=sector, industry=industry,
        sources=sources if sources is not None else [SourceStatus("fixture", True, FETCHED_AT, 10 ** 9)],
        fetched_at=FETCHED_AT)


def fetched(co: CompanyData, peers=None, recon=None) -> Fetched:
    return Fetched(co, peers or [], recon, 0.0, FETCHED_AT)


def peer(symbol, pe=20.0, fwd_pe=18.0, pb=3.0, ev_ebitda=12.0, ps=4.0, gm=0.5, pfcf=22.0) -> PeerData:
    def q(v, k):
        return fig(v, YAHOO, k, unit="x", label=f"{symbol} {k}", fetched_at=FETCHED_AT)
    return PeerData(symbol, f"{symbol} peer", True,
                    {"pe": q(pe, "pe"), "fwd_pe": q(fwd_pe, "fwd_pe"), "pb": q(pb, "pb"),
                     "ev_ebitda": q(ev_ebitda, "ev_ebitda"), "ps": q(ps, "ps"),
                     "pgp": q(ps / gm if ps and gm else None, "pgp"), "pfcf": q(pfcf, "pfcf")},
                    fig(gm, YAHOO, "grossMargins", unit="pct", fetched_at=FETCHED_AT))


def _grow(start, rate, n=4):
    """Values newest-first growing at `rate` a year, oldest = start."""
    vals = [start * (1 + rate) ** i for i in range(n)]
    return list(reversed(vals))


# ---------------------------------------------------------------------- fixture catalogue
def startup():
    rev = _grow(50e6, 0.05)
    return make_company("STRT", price=5.0, shares=200e6, industry="Biotechnology", sector="Healthcare", rows={
        "revenue": rev, "gross_profit": [r * 0.4 for r in rev], "operating_income": [-r * 0.8 for r in rev],
        "net_income": [-r * 0.8 for r in rev], "ocf": [-30e6] * 4, "capex": [-5e6] * 4,
        "cash": [150e6, 180e6, 210e6, 240e6], "debt": [0, 0, 0, 0], "equity": [160e6, 190e6, 220e6, 250e6],
        "shares": [200e6, 190e6, 180e6, 170e6], "sbc": [6e6] * 4,
        "current_assets": [170e6] * 4, "current_liabilities": [20e6] * 4})


def hyper_growth():
    rev = _grow(400e6, 0.40)
    return make_company("HYPR", price=60.0, shares=300e6, rows={
        "revenue": rev, "gross_profit": [r * 0.75 for r in rev],
        "operating_income": [-r * m for r, m in zip(rev, (0.10, 0.15, 0.20, 0.25))],
        "net_income": [-r * m for r, m in zip(rev, (0.09, 0.14, 0.19, 0.24))],
        "ocf": [r * 0.05 for r in rev], "capex": [-r * 0.03 for r in rev], "sbc": [r * 0.12 for r in rev],
        "cash": [900e6] * 4, "debt": [200e6] * 4, "equity": [1.2e9] * 4,
        "shares": [300e6, 290e6, 280e6, 270e6]})


def operating_leverage():
    rev = _grow(2e9, 0.20)
    oms = (0.18, 0.15, 0.12, 0.09)
    oi = [r * m for r, m in zip(rev, oms)]
    return make_company("OPLV", price=120.0, shares=500e6, rows={
        "revenue": rev, "gross_profit": [r * 0.65 for r in rev], "operating_income": oi,
        "net_income": [o * 0.8 for o in oi], "ebitda": [o * 1.2 for o in oi], "ocf": [o * 1.1 for o in oi],
        "capex": [-r * 0.04 for r in rev], "sbc": [r * 0.04 for r in rev], "buybacks": [-50e6] * 4,
        "cash": [1.5e9] * 4, "debt": [500e6] * 4, "equity": [3e9] * 4, "interest_expense": [20e6] * 4,
        "shares": [500e6, 500e6, 501e6, 502e6], "pretax_income": [o * 0.98 for o in oi],
        "tax_provision": [o * 0.98 * 0.21 for o in oi]})


def capital_return():
    rev = _grow(10e9, 0.04)
    oi = [r * 0.25 for r in rev]
    ocf = [r * 0.28 for r in rev]
    return make_company("CAPR", price=150.0, shares=1e9, industry="Household & Personal Products",
                        sector="Consumer Defensive", rows={
        "revenue": rev, "gross_profit": [r * 0.50 for r in rev], "operating_income": oi,
        "net_income": [o * 0.78 for o in oi], "ebitda": [o * 1.15 for o in oi], "ocf": ocf,
        "capex": [-r * 0.04 for r in rev], "dividends": [-o * 0.35 for o in ocf],
        "buybacks": [-o * 0.30 for o in ocf], "sbc": [r * 0.01 for r in rev], "cash": [2e9] * 4,
        "debt": [6e9] * 4, "equity": [12e9] * 4, "interest_expense": [200e6] * 4,
        "shares": [1.00e9, 1.01e9, 1.02e9, 1.03e9], "depreciation": [r * 0.03 for r in rev],
        "pretax_income": [o * 0.95 for o in oi], "tax_provision": [o * 0.95 * 0.22 for o in oi],
        "current_assets": [5e9] * 4, "current_liabilities": [4e9] * 4})


def decline():
    rev = _grow(5e9, -0.08)
    oi = [r * 0.06 for r in rev]
    return make_company("DECL", price=20.0, shares=400e6, industry="Communication Equipment", rows={
        "revenue": rev, "gross_profit": [r * 0.35 for r in rev], "operating_income": oi,
        "net_income": [o * 0.7 for o in oi], "ebitda": [o * 2 for o in oi], "ocf": [o * 1.5 for o in oi],
        "capex": [-r * 0.02 for r in rev], "dividends": [-100e6] * 4, "cash": [800e6] * 4,
        "debt": [1.2e9] * 4, "equity": [4e9] * 4, "current_assets": [2e9] * 4,
        "current_liabilities": [1.1e9] * 4, "shares": [400e6] * 4, "interest_expense": [60e6] * 4})


def bank():
    rev = _grow(20e9, 0.05)
    ni = [r * 0.30 for r in rev]
    return make_company("BANK.AX", price=110.0, shares=1.7e9, currency="AUD", industry="Banks—Diversified",
                        sector="Financial Services", rows={
        "revenue": rev, "operating_income": [n * 1.4 for n in ni], "net_income": ni,
        "ocf": [r * 0.5 for r in rev], "dividends": [-n * 0.75 for n in ni], "equity": [75e9] * 4,
        "debt": [150e9] * 4, "cash": [80e9] * 4, "shares": [1.7e9] * 4, "interest_expense": [15e9] * 4})


def reit():
    rev = _grow(1e9, 0.03)
    ni = [r * 0.45 for r in rev]
    return make_company("REIT.AX", price=4.0, shares=3e9, currency="AUD", industry="REIT—Retail",
                        sector="Real Estate", rows={
        "revenue": rev, "gross_profit": [r * 0.7 for r in rev], "operating_income": [r * 0.6 for r in rev],
        "net_income": ni, "depreciation": [r * 0.05 for r in rev], "ocf": [r * 0.5 for r in rev],
        "dividends": [-r * 0.45 for r in rev], "equity": [12e9] * 4, "debt": [5e9] * 4, "cash": [0.3e9] * 4,
        "ebitda": [r * 0.65 for r in rev], "shares": [3e9] * 4, "interest_expense": [0.2e9] * 4})


def miner():
    rev = [60e9, 52e9, 66e9, 58e9]
    ni = [12e9, 8e9, 20e9, 10e9]
    return make_company("MINE.AX", price=45.0, shares=5e9, currency="AUD", fin_currency="USD", fx=1.5,
                        industry="Other Industrial Metals & Mining", sector="Basic Materials", rows={
        "revenue": rev, "gross_profit": [r * 0.45 for r in rev], "operating_income": [n * 1.6 for n in ni],
        "net_income": ni, "ebitda": [n * 2.5 for n in ni], "ocf": [n * 1.8 for n in ni],
        "capex": [-8e9] * 4, "dividends": [-n * 0.6 for n in ni], "cash": [12e9] * 4, "debt": [20e9] * 4,
        "equity": [50e9] * 4, "shares": [5e9] * 4, "interest_expense": [1e9] * 4})


def negative_fcf():
    rev = _grow(1e9, 0.12)
    return make_company("NFCF", price=30.0, shares=100e6, industry="Specialty Industrial Machinery",
                        sector="Industrials", rows={
        "revenue": rev, "gross_profit": [r * 0.3 for r in rev], "operating_income": [r * 0.05 for r in rev],
        "net_income": [r * 0.03 for r in rev], "ocf": [r * 0.02 for r in rev], "capex": [-r * 0.10 for r in rev],
        "ebitda": [r * 0.09 for r in rev], "cash": [100e6] * 4, "debt": [300e6] * 4, "equity": [600e6] * 4,
        "shares": [100e6] * 4})


def short_history():
    return make_company("NEW", price=10.0, shares=50e6, rows={
        "revenue": [80e6], "gross_profit": [40e6], "operating_income": [10e6], "net_income": [8e6],
        "ocf": [9e6], "capex": [-2e6], "cash": [30e6], "debt": [0], "equity": [60e6], "shares": [50e6]})


def missing_fields():
    return make_company("MISS", price=12.0, shares=80e6, rows={
        "revenue": [300e6, 280e6, 260e6], "net_income": [20e6, 18e6, 15e6]})


def no_price():
    co = make_company("NOPX", rows={"revenue": [1e9, 0.9e9]})
    co.price = na("Price", "no quote", unit="USD", source=YAHOO)
    return co


ALL = {"startup": startup, "hyper_growth": hyper_growth, "operating_leverage": operating_leverage,
       "capital_return": capital_return, "decline": decline, "bank": bank, "reit": reit, "miner": miner,
       "negative_fcf": negative_fcf, "short_history": short_history, "missing_fields": missing_fields,
       "no_price": no_price}
