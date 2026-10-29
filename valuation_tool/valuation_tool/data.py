"""Market data from Yahoo Finance through yfinance (an unofficial, free API)."""
from __future__ import annotations

import math

import yfinance as yf

# Market name -> Yahoo ticker suffix
EXCHANGES = {
    "US (NYSE / Nasdaq)": "",
    "Australia (ASX)": ".AX",
    "India (NSE)": ".NS",
    "India (BSE)": ".BO",
    "Japan (Tokyo)": ".T",
    "UK (London)": ".L",
    "Germany (Xetra)": ".DE",
    "France (Paris)": ".PA",
    "Netherlands (Amsterdam)": ".AS",
    "Switzerland (SIX)": ".SW",
    "Italy (Milan)": ".MI",
    "Spain (Madrid)": ".MC",
    "Sweden (Stockholm)": ".ST",
    "Denmark (Copenhagen)": ".CO",
    "Norway (Oslo)": ".OL",
    "Finland (Helsinki)": ".HE",
    "Belgium (Brussels)": ".BR",
}

EXAMPLES = {
    "": "AAPL", ".AX": "BHP", ".NS": "RELIANCE", ".BO": "500325", ".T": "7203",
    ".L": "SHEL", ".DE": "SAP", ".PA": "MC", ".AS": "ASML", ".SW": "NESN",
    ".MI": "ENI", ".MC": "ITX", ".ST": "VOLV-B", ".CO": "NOVO-B", ".OL": "EQNR",
    ".HE": "NOKIA", ".BR": "ABI",
}

# Starting assumptions per market. These are approximate: check the current
# 10-year government bond yield and update `rf` before relying on results.
_EURO = {"rf": 0.027, "erp": 0.055, "tg": 0.020, "tax": 0.25}
MARKET_DEFAULTS = {
    "": {"rf": 0.042, "erp": 0.050, "tg": 0.025, "tax": 0.21},
    ".AX": {"rf": 0.044, "erp": 0.055, "tg": 0.025, "tax": 0.30},
    ".NS": {"rf": 0.065, "erp": 0.070, "tg": 0.045, "tax": 0.25},
    ".BO": {"rf": 0.065, "erp": 0.070, "tg": 0.045, "tax": 0.25},
    ".T": {"rf": 0.018, "erp": 0.055, "tg": 0.010, "tax": 0.30},
    ".L": {"rf": 0.045, "erp": 0.055, "tg": 0.020, "tax": 0.25},
    ".DE": _EURO, ".PA": _EURO, ".AS": _EURO, ".MI": _EURO,
    ".MC": _EURO, ".HE": _EURO, ".BR": _EURO,
    ".SW": {"rf": 0.005, "erp": 0.055, "tg": 0.015, "tax": 0.20},
    ".ST": {"rf": 0.025, "erp": 0.055, "tg": 0.020, "tax": 0.21},
    ".CO": {"rf": 0.024, "erp": 0.055, "tg": 0.020, "tax": 0.22},
    ".OL": {"rf": 0.040, "erp": 0.055, "tg": 0.020, "tax": 0.22},
}

_SUFFIXES = sorted((s for s in EXCHANGES.values() if s), key=len, reverse=True)
_MINOR_UNITS = {"GBp": ("GBP", 100), "GBX": ("GBP", 100), "ZAc": ("ZAR", 100), "ILA": ("ILS", 100)}


def suffix_of(symbol: str) -> str:
    for sfx in _SUFFIXES:
        if symbol.endswith(sfx):
            return sfx
    return ""


def to_symbol(raw: str, suffix: str) -> str:
    """Turn what the user typed into a Yahoo symbol. Full symbols pass through."""
    s = raw.strip().upper().replace(" ", "")
    if not s:
        return ""
    if suffix_of(s):
        return s
    if suffix == "":
        return s.replace(".", "-")  # BRK.B -> BRK-B
    return s + suffix


def _num(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) or math.isinf(x) else x


def _series(df, names):
    """First matching statement row as (values newest-first, year labels)."""
    if df is None or getattr(df, "empty", True):
        return [], []
    df = df.reindex(sorted(df.columns, reverse=True), axis=1)
    for name in names:
        if name in df.index:
            row = df.loc[name]
            pairs = [(_num(v), c) for c, v in row.items() if _num(v) is not None]
            if pairs:
                return [v for v, _ in pairs], [str(getattr(c, "year", c)) for _, c in pairs]
    return [], []


def _yearly(df, names):
    """{year: value}, newest first."""
    values, years = _series(df, names)
    return dict(zip(years, values))


def _normalise_ccy(ccy):
    """Return (currency, divisor) so pence-quoted prices become pounds, etc."""
    if ccy in _MINOR_UNITS:
        return _MINOR_UNITS[ccy]
    return (ccy.upper() if ccy else ccy), 1


def fx_rate(src: str, dst: str) -> float:
    if not src or not dst or src == dst:
        return 1.0
    t = yf.Ticker(f"{src}{dst}=X")
    rate = None
    try:
        rate = _num(t.fast_info["last_price"])
    except Exception:
        pass
    if not rate:
        hist = t.history(period="5d")
        if not hist.empty:
            rate = _num(hist["Close"].iloc[-1])
    if not rate:
        raise ValueError(f"Couldn't get the {src}/{dst} exchange rate.")
    return rate


def fetch_company(symbol: str) -> dict:
    t = yf.Ticker(symbol)
    try:
        info = t.info or {}
    except Exception:
        info = {}

    price = _num(info.get("currentPrice")) or _num(info.get("regularMarketPrice"))
    if price is None:
        try:
            price = _num(t.fast_info["last_price"])
        except Exception:
            price = None
    if price is None:
        raise ValueError("No price found. The ticker may be wrong or delisted.")

    currency, div = _normalise_ccy(info.get("currency") or "")
    price /= div
    fin_ccy, fin_div = _normalise_ccy(info.get("financialCurrency") or currency)
    rate = fx_rate(fin_ccy, currency) / fin_div  # converts reported figures into price currency

    shares = _num(info.get("sharesOutstanding")) or _num(info.get("impliedSharesOutstanding"))
    if not shares:
        try:
            shares = _num(t.fast_info["shares"])
        except Exception:
            shares = None

    cf, inc, bs = t.cashflow, t.income_stmt, t.balance_sheet

    def money(df, names):
        return {y: v * rate for y, v in _yearly(df, names).items()}

    fin = {
        "revenue": money(inc, ["Total Revenue", "Operating Revenue"]),
        "gross_profit": money(inc, ["Gross Profit"]),
        "operating_income": money(inc, ["Operating Income", "Total Operating Income As Reported"]),
        "net_income": money(inc, ["Net Income Common Stockholders", "Net Income"]),
        "ebitda": money(inc, ["EBITDA", "Normalized EBITDA"]),
        "interest_expense": money(inc, ["Interest Expense", "Interest Expense Non Operating"]),
        "pretax_income": money(inc, ["Pretax Income"]),
        "tax_provision": money(inc, ["Tax Provision"]),
        "ocf": money(cf, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"]),
        "capex": money(cf, ["Capital Expenditure"]),
        "fcf": money(cf, ["Free Cash Flow"]),
        "sbc": money(cf, ["Stock Based Compensation"]),
        "dividends": money(cf, ["Cash Dividends Paid", "Common Stock Dividend Paid"]),
        "buybacks": money(cf, ["Repurchase Of Capital Stock", "Common Stock Payments"]),
        "debt": money(bs, ["Total Debt"]),
        "cash": money(bs, ["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"]),
        "equity": money(bs, ["Common Stock Equity", "Stockholders Equity"]),
        "invested_capital": money(bs, ["Invested Capital"]),
        "current_assets": money(bs, ["Current Assets"]),
        "current_liabilities": money(bs, ["Current Liabilities"]),
        "shares": _yearly(bs, ["Ordinary Shares Number", "Share Issued"]),  # a count, not money
    }
    if not fin["fcf"] and fin["ocf"] and fin["capex"]:  # capex is reported as a negative number
        fin["fcf"] = {y: fin["ocf"][y] + fin["capex"][y] for y in fin["ocf"] if y in fin["capex"]}
    if not fin["ebitda"] and _num(info.get("ebitda")):
        fin["ebitda"] = {"TTM": _num(info["ebitda"]) * rate}

    def last(key):
        return next(iter(fin[key].values()), None) if fin[key] else None

    net_income, equity = last("net_income"), last("equity")
    return {
        "symbol": symbol,
        "name": info.get("longName") or info.get("shortName") or symbol,
        "sector": info.get("sector") or "",
        "industry": info.get("industry") or "",
        "summary": info.get("longBusinessSummary") or "",
        "insider_pct": _num(info.get("heldPercentInsiders")),
        "currency": currency,
        "fin_currency": fin_ccy,
        "fx_rate": rate * fin_div if fin_ccy != currency else 1.0,
        "price": price,
        "shares": shares,
        "market_cap": price * shares if shares else None,
        "beta": _num(info.get("beta")),
        "fin": fin,
        "fcf": list(fin["fcf"].values()),
        "fcf_years": list(fin["fcf"].keys()),
        "net_income": net_income,
        "revenue": last("revenue"),
        "gross_profit": last("gross_profit"),
        "ebitda": last("ebitda"),
        "equity": equity,
        "debt": last("debt"),
        "cash": last("cash"),
        "eps": net_income / shares if net_income is not None and shares else None,
        "bvps": equity / shares if equity is not None and shares else None,
    }


def fetch_peer_multiples(symbols: list[str]) -> list[dict]:
    out = []
    for s in symbols:
        try:
            info = yf.Ticker(s).info or {}
        except Exception:
            info = {}
        ps, gm = _num(info.get("priceToSalesTrailing12Months")), _num(info.get("grossMargins"))
        out.append({
            "symbol": s,
            "name": info.get("shortName") or info.get("longName") or "not found",
            "pe": _num(info.get("trailingPE")),
            "pb": _num(info.get("priceToBook")),
            "ev_ebitda": _num(info.get("enterpriseToEbitda")),
            "ps": ps,
            "pgp": ps / gm if ps and gm and gm > 0 else None,
        })
    return out
