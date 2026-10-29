"""Normalised company data and the data-source interface.

The rest of the app depends only on `CompanyData` / `PeerData` and the `MarketDataSource`
protocol, so yfinance can be replaced by a paid provider without touching the core (§5.1, §13).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from app.data.provenance import Figure, Series, calc, latest, na


@dataclass
class SourceStatus:
    name: str
    ok: bool
    fetched_at: str | None = None
    ttl_s: int | None = None
    from_cache: bool = False
    stale: bool = False
    error: str | None = None
    url: str | None = None


# concept -> (statement, candidate row labels, is_money). Labels from the prototype's data.py.
STATEMENT_ROWS: dict[str, tuple[str, list[str], bool]] = {
    "revenue": ("income", ["Total Revenue", "Operating Revenue"], True),
    "gross_profit": ("income", ["Gross Profit"], True),
    "operating_income": ("income", ["Operating Income", "Total Operating Income As Reported"], True),
    "net_income": ("income", ["Net Income Common Stockholders", "Net Income"], True),
    "ebitda": ("income", ["EBITDA", "Normalized EBITDA"], True),
    "interest_expense": ("income", ["Interest Expense", "Interest Expense Non Operating"], True),
    "pretax_income": ("income", ["Pretax Income"], True),
    "tax_provision": ("income", ["Tax Provision"], True),
    "depreciation": ("cashflow", ["Depreciation And Amortization", "Depreciation Amortization Depletion",
                                  "Reconciled Depreciation"], True),
    "ocf": ("cashflow", ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"], True),
    "capex": ("cashflow", ["Capital Expenditure"], True),
    "fcf": ("cashflow", ["Free Cash Flow"], True),
    "sbc": ("cashflow", ["Stock Based Compensation"], True),
    "dividends": ("cashflow", ["Cash Dividends Paid", "Common Stock Dividend Paid"], True),
    "buybacks": ("cashflow", ["Repurchase Of Capital Stock", "Common Stock Payments"], True),
    "debt": ("balance", ["Total Debt"], True),
    "lease_obligations": ("balance", ["Capital Lease Obligations"], True),
    "cash": ("balance", ["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"],
             True),
    "equity": ("balance", ["Common Stock Equity", "Stockholders Equity"], True),
    "invested_capital": ("balance", ["Invested Capital"], True),
    "current_assets": ("balance", ["Current Assets"], True),
    "current_liabilities": ("balance", ["Current Liabilities"], True),
    "shares": ("balance", ["Ordinary Shares Number", "Share Issued"], False),
}

INCOME_CONCEPTS = ("revenue", "net_income", "operating_income")


def derive_fcf(statements: dict[str, Series], unit: str) -> None:
    """§5.2: FCF = OCF + capex (capex reported negative) when the FCF row is missing."""
    ocf, capex = statements.get("ocf", {}), statements.get("capex", {})
    if statements.get("fcf") or not ocf or not capex:
        return
    statements["fcf"] = {
        p: calc(o.value + capex[p].value, "fcf", "operating cash flow + capex", [o, capex[p]], unit=unit, period=p)
        for p, o in ocf.items() if p in capex and o.ok and capex[p].ok}


@dataclass
class CompanyData:
    symbol: str
    market_key: str
    name: str
    currency: str  # quote currency, major units
    fin_currency: str  # reporting currency
    price: Figure
    shares: Figure
    fx: Figure  # reporting -> quote currency rate applied to statement money values
    beta: Figure
    insider_pct: Figure
    forward_eps: Figure
    high_52w: Figure
    return_6m: Figure
    return_12m: Figure
    volatility_1y: Figure
    ebitda_ttm: Figure
    statements: dict[str, Series] = field(default_factory=dict)
    sector: str = ""
    industry: str = ""
    summary: str = ""
    quote_type: str = "EQUITY"
    last_fiscal_year_end: str | None = None
    sources: list[SourceStatus] = field(default_factory=list)
    fetched_at: str | None = None

    def s(self, concept: str) -> Series:
        return self.statements.get(concept, {})

    def last(self, concept: str) -> Figure:
        f = latest(self.s(concept))
        return f if f is not None else na(concept.replace("_", " "), "not reported by the data source")

    @property
    def income_years(self) -> int:
        periods = set()
        for c in INCOME_CONCEPTS:
            periods |= {p for p, f in self.s(c).items() if f.ok}
        return len(periods)

    @property
    def market_cap(self) -> float | None:
        if self.price.ok and self.shares.ok:
            return self.price.value * self.shares.value
        return None


@dataclass
class PeerData:
    symbol: str
    name: str
    ok: bool
    multiples: dict[str, Figure] = field(default_factory=dict)  # pe, fwd_pe, pb, ev_ebitda, ps, pgp, pfcf
    gross_margin: Figure | None = None
    error: str | None = None


class MarketDataSource(Protocol):
    def company(self, symbol: str) -> CompanyData: ...

    def peer(self, symbol: str) -> PeerData: ...

    def search(self, query: str) -> list[dict]: ...
