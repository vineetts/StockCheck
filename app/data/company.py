"""Normalised company data: provider JSON to provenance-carrying figures (SPEC §5.2)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from app.data.provenance import Figure, missing, number
from app.data.registry import major_currency
from app.data.yahoo import iso

PRICE_SOURCE = "Price and profile"
Series = dict[str, Figure]          # {ISO period end: Figure}, newest first

# concept -> (statement, possible row labels in order of preference, is money).
# "income:Label" looks in another statement. Many ASX companies report direct cash flows only.
ROWS = {
    "revenue": ("income", ["Total Revenue", "Operating Revenue"], True),
    "gross_profit": ("income", ["Gross Profit"], True),
    "operating_income": ("income", ["Operating Income", "Total Operating Income As Reported"], True),
    "ebit": ("income", ["EBIT"], True),
    "op_income_reported": ("income", ["Total Operating Income As Reported"], True),
    "net_income": ("income", ["Net Income Common Stockholders", "Net Income"], True),
    "net_income_total": ("income", ["Net Income"], True),
    "ebitda": ("income", ["EBITDA", "Normalized EBITDA"], True),
    "interest_expense": ("income", ["Interest Expense", "Interest Expense Non Operating"], True),
    "pretax_income": ("income", ["Pretax Income"], True),
    "tax_provision": ("income", ["Tax Provision"], True),
    "da": ("cashflow", ["Depreciation And Amortization", "Depreciation Amortization Depletion",
                        "Depreciation", "income:Reconciled Depreciation"], True),
    "gain_on_sale": ("cashflow", ["Gain Loss On Sale Of PPE", "Gain Loss On Sale Of Business"], True),
    "ocf": ("cashflow", ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities",
                         "Cash Flowsfromusedin Operating Activities Direct"], True),
    "capex": ("cashflow", ["Capital Expenditure"], True),
    "fcf": ("cashflow", ["Free Cash Flow"], True),
    "sbc": ("cashflow", ["Stock Based Compensation"], True),
    "dividends": ("cashflow", ["Cash Dividends Paid", "Common Stock Dividend Paid"], True),
    "buybacks": ("cashflow", ["Repurchase Of Capital Stock", "Common Stock Payments"], True),
    "debt": ("balance", ["Total Debt"], True),
    "leases": ("balance", ["Capital Lease Obligations"], True),
    "cash": ("balance", ["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"], True),
    "equity": ("balance", ["Common Stock Equity", "Stockholders Equity"], True),
    "invested_capital": ("balance", ["Invested Capital"], True),
    "current_assets": ("balance", ["Current Assets"], True),
    "current_liabilities": ("balance", ["Current Liabilities"], True),
    "shares": ("balance", ["Ordinary Shares Number", "Share Issued"], False),
}
# Rows companies leave out when there is nothing to report. Treated as zero, and labelled,
# only when the statement they belong to exists for that period. Yahoo often returns a
# near-empty oldest year, so a period counts as existing only if one of these rows has it.
STATEMENT_EXISTS = {"balance": ["Total Assets", "Common Stock Equity", "Stockholders Equity"],
                    "cashflow": ["Operating Cash Flow", "Cash Flowsfromusedin Operating Activities Direct",
                                 "Financing Cash Flow"]}
ZERO_IF_UNREPORTED = {"dividends": "cashflow", "buybacks": "cashflow", "debt": "balance"}
LABELS = {"price": "a price", "shares": "a share count", "high52": "a 52-week high", "low52": "a 52-week low",
          "beta": "a beta", "insider_pct": "insider ownership", "analyst_target": "a price target",
          "analyst_count": "an analyst count"}
STATEMENT_PAGE = {"income": "financials", "balance": "balance-sheet", "cashflow": "cash-flow"}


@dataclass
class SourceStatus:
    name: str
    status: str                     # fetched, cached, stale, failed, skipped
    fetched_at: str = ""
    detail: str = ""


@dataclass
class ReconItem:
    concept: str
    period: str
    yahoo: float
    other: float
    gap: float
    status: str                     # match, replaced, unresolved, blocked
    detail: str = ""


@dataclass
class Company:
    symbol: str
    name: str
    market: str
    currency: str
    fin_currency: str
    quote_type: str = ""
    sector: str = ""
    industry: str = ""
    summary: str = ""
    facts: dict[str, Figure] = field(default_factory=dict)
    series: dict[str, Series] = field(default_factory=dict)
    sources: list[SourceStatus] = field(default_factory=list)
    recon: list[ReconItem] = field(default_factory=list)

    def fact(self, key: str) -> Figure:
        return self.facts.get(key) or missing("not reported by the data source")

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if isinstance(v, str)}
        d["facts"] = {k: f.to_dict() for k, f in self.facts.items()}
        d["series"] = {k: {p: f.to_dict() for p, f in s.items()} for k, s in self.series.items()}
        d["sources"] = [asdict(s) for s in self.sources]
        d["recon"] = [asdict(r) for r in self.recon]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Company":
        d = dict(d)
        d["facts"] = {k: Figure.from_dict(f) for k, f in d["facts"].items()}
        d["series"] = {k: {p: Figure.from_dict(f) for p, f in s.items()} for k, s in d["series"].items()}
        d["sources"] = [SourceStatus(**s) for s in d["sources"]]
        d["recon"] = [ReconItem(**r) for r in d["recon"]]
        return cls(**d)


def fin_currency_of(info: dict) -> tuple[str, str]:
    """(price currency, reporting currency), both in major units."""
    ccy, _ = major_currency(info.get("currency") or "")
    fin, _ = major_currency(info.get("financialCurrency") or ccy)
    return ccy, fin


def build_series(statements: dict, *, source: str, urls: dict, fetched_at: str,
                 rate: float | None, fx_note: str, fin_div: int = 1) -> dict[str, Series]:
    """Map statement rows to concepts and convert money to the price currency."""
    periods = {k: sorted({p for name in names for p in (statements.get(k) or {}).get(name, {})}, reverse=True)
               for k, names in STATEMENT_EXISTS.items()}
    out: dict[str, Series] = {}
    for concept, (stmt, labels, is_money) in ROWS.items():
        stmt, label = _choose_row(statements, stmt, labels)
        if label is None or (is_money and rate is None):
            out[concept] = {}
            continue
        rows = statements[stmt]
        mult = rate / fin_div if is_money else 1.0
        out[concept] = {
            p: Figure(v * mult, source=source, field=label, period=p, as_of=p, fetched_at=fetched_at,
                      url=urls.get(stmt, ""), fx=fx_note if is_money else "")
            for p, v in sorted(rows[label].items(), reverse=True)}

    out["fcf"] = _with_derived_fcf(out)
    if rate is not None:
        for concept, stmt in ZERO_IF_UNREPORTED.items():
            _fill_unreported(out, concept, periods.get(stmt, []), source, fetched_at, urls.get(stmt, ""))
    return out


def _choose_row(statements: dict, stmt: str, labels: list[str]) -> tuple[str, str | None]:
    """The preferred row among those reaching the newest period.

    Yahoo sometimes leaves the latest year out of one row and fills it in another. Rows are
    never merged, because their definitions differ.
    """
    found = []
    for order, name in enumerate(labels):
        where, _, label = name.rpartition(":")
        where = where or stmt
        cells = (statements.get(where) or {}).get(label)
        if cells:
            found.append((max(cells), -order, where, label))
    return max(found)[2:] if found else (stmt, None)


def _with_derived_fcf(series: dict[str, Series]) -> Series:
    """Reported FCF, completed with OCF + capex (capex is negative) where the row is missing."""
    fcf = dict(series["fcf"])
    for p, ocf in series["ocf"].items():
        capex = series["capex"].get(p)
        if p not in fcf and capex:
            fcf[p] = Figure(ocf.value + capex.value, formula="operating cash flow + capex (negative)",
                            inputs=(("operating cash flow", ocf), ("capex", capex)), period=p)
    return dict(sorted(fcf.items(), reverse=True))


def _fill_unreported(series, concept, periods, source, fetched_at, url):
    filled = dict(series[concept])
    for p in periods:
        if p in filled:
            continue
        if concept == "debt" and p in series["interest_expense"] and series["interest_expense"][p].value:
            continue                # interest is paid, so debt exists but was not reported
        filled[p] = Figure(0.0, source=source, field=f"no {concept} row", period=p, as_of=p,
                           fetched_at=fetched_at, url=url,
                           estimate=f"no {concept} reported in a statement that exists for this period, taken as zero")
    series[concept] = dict(sorted(filled.items(), reverse=True))


def build_company(symbol: str, market_key: str, info: dict, statements: dict, forward: dict,
                  fx: dict | None, *, source: str, url, info_at: str, statements_at: str) -> Company:
    raw_ccy = info.get("currency") or ""
    ccy, div = major_currency(raw_ccy)
    raw_fin = info.get("financialCurrency") or ccy
    fin, fin_div = major_currency(raw_fin)
    rate = 1.0 if fin == ccy else number((fx or {}).get("rate"))
    fx_note = f"{fin} to {ccy} at {rate:.6g} ({fx['as_of']})" if fin != ccy and rate else ""
    page = url(symbol)

    def fact(key: str, *fields: str, divide: float = 1, currency_fx: float = 1.0, note: str = "") -> Figure:
        for f in fields:
            v = number(info.get(f))
            if v is not None:
                return Figure(v / divide * currency_fx, source=source, field=f, fetched_at=info_at, url=page,
                              as_of=iso(info.get("regularMarketTime")) if key == "price" else "", fx=note)
        return missing(f"{source} did not report {LABELS.get(key, key)}")

    c = Company(symbol=symbol, name=info.get("longName") or info.get("shortName") or symbol,
                market=market_key, currency=ccy, fin_currency=fin, quote_type=info.get("quoteType") or "",
                sector=info.get("sector") or "", industry=info.get("industry") or "",
                summary=info.get("longBusinessSummary") or "")
    minor = f"{raw_ccy} to {ccy}, divided by {div}" if div != 1 else ""
    c.facts = {
        "price": fact("price", "currentPrice", "regularMarketPrice", divide=div, note=minor),
        "high52": fact("high52", "fiftyTwoWeekHigh", divide=div, note=minor),
        "low52": fact("low52", "fiftyTwoWeekLow", divide=div, note=minor),
        # Implied shares cover every share class; sharesOutstanding only the quoted one.
        "shares": fact("shares", "impliedSharesOutstanding", "sharesOutstanding"),
        "beta": fact("beta", "beta"),
        "insider_pct": fact("insider_pct", "heldPercentInsiders"),
        "analyst_target": fact("analyst_target", "targetMedianPrice", divide=div, note=minor),
        "analyst_count": fact("analyst_count", "numberOfAnalystOpinions"),
    }
    if not c.fact("shares").ok or c.fact("shares").value <= 0:
        c.facts["shares"] = balance_sheet_shares(statements, source, statements_at, url(symbol, "balance-sheet"))
    if fin != ccy:
        c.facts["fx"] = (Figure(rate, source=source, field=f"{fin}{ccy}=X", as_of=fx["as_of"], fetched_at=info_at,
                                url=url(f"{fin}{ccy}=X")) if rate
                         else missing(f"no {fin}/{ccy} exchange rate, so reported figures cannot be converted"))
    c.facts["forward_eps"] = _forward_eps(forward, info, ccy, div, fin, rate, fx_note, source, url(symbol, "analysis"),
                                          info_at)
    urls = {k: url(symbol, p) for k, p in STATEMENT_PAGE.items()}
    c.series = build_series(statements, source=source, urls=urls, fetched_at=statements_at,
                            rate=rate, fx_note=fx_note, fin_div=fin_div)
    return c


def balance_sheet_shares(statements: dict, source: str, fetched_at: str, url: str) -> Figure:
    """The newest count in the balance sheet, for companies whose profile has none."""
    _, label = _choose_row(statements, "balance", ROWS["shares"][1])
    period, value = max(statements["balance"][label].items()) if label else ("", 0)
    if value <= 0:
        return missing(f"{source} did not report a share count")
    return Figure(value, source=source, field=label, period=period, as_of=period, fetched_at=fetched_at, url=url,
                  estimate=f"no current count, so the balance sheet of {period} is used")


def _forward_eps(forward, info, ccy, div, fin, rate, fx_note, source, url, fetched_at) -> Figure:
    """Consensus EPS in the price currency. Never guesses which currency an estimate is in."""
    eps, est_ccy = number(forward.get("eps")), forward.get("currency") or ""
    base = dict(source=source, fetched_at=fetched_at, url=url)
    if eps is not None and est_ccy:
        major, d = major_currency(est_ccy)
        if major == ccy:
            return Figure(eps / d, field="earnings_estimate +1y avg", **base)
        if major == fin and rate:
            return Figure(eps / d * rate, field="earnings_estimate +1y avg", fx=fx_note, **base)
        return missing(f"consensus EPS is in {major}, which has no exchange rate here")
    plain = number(info.get("forwardEps"))
    if plain is not None and ccy == fin and div == 1:
        return Figure(plain, field="forwardEps", **base)
    if plain is not None or eps is not None:
        return missing("the currency of the consensus EPS is not stated")
    return missing("no consensus forward EPS")
