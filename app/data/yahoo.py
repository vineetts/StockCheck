"""Yahoo Finance through yfinance (unofficial, personal use).

The only module that imports yfinance. Everything returned is plain JSON data, so a
paid provider can replace this class by implementing the same `Provider` methods.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Protocol

from app.data.provenance import number

INFO_KEYS = [
    "quoteType", "longName", "shortName", "sector", "industry", "longBusinessSummary", "currency",
    "financialCurrency", "currentPrice", "regularMarketPrice", "regularMarketTime", "sharesOutstanding",
    "impliedSharesOutstanding", "beta", "heldPercentInsiders", "fiftyTwoWeekHigh", "fiftyTwoWeekLow",
    "fiftyTwoWeekChange", "52WeekChange", "forwardEps", "forwardPE", "trailingPE", "marketCap",
    "totalRevenue", "grossMargins", "ebitda", "totalDebt", "totalCash", "freeCashflow", "bookValue",
    "netIncomeToCommon", "country", "website", "lastFiscalYearEnd", "mostRecentQuarter",
    "targetMedianPrice", "numberOfAnalystOpinions", "recommendationKey", "lastSplitDate", "lastSplitFactor",
]
STATEMENTS = {"income": "income_stmt", "balance": "balance_sheet", "cashflow": "cashflow"}


class NotFound(ValueError):
    """The ticker does not exist at the provider."""


class Provider(Protocol):
    name: str

    def info(self, symbol: str) -> dict: ...
    def statements(self, symbol: str) -> dict: ...
    def forward_eps(self, symbol: str) -> dict: ...
    def fx(self, src: str, dst: str) -> dict: ...
    def search(self, text: str) -> list[dict]: ...
    def url(self, symbol: str, page: str = "") -> str: ...


def _frame_to_json(df) -> dict:
    """{row label: {ISO period end: value}}, newest first, empty cells dropped."""
    if df is None or getattr(df, "empty", True):
        return {}
    out = {}
    for label, row in df.iterrows():
        cells = {}
        for col, v in sorted(row.items(), key=lambda kv: str(kv[0]), reverse=True):
            if number(v) is not None:
                cells[str(col)[:10]] = number(v)
        if cells:
            out[str(label)] = cells
    return out


class YahooProvider:
    name = "Yahoo Finance"

    def __init__(self, attempts: int = 3, backoff_s: float = 0.5):
        self.attempts, self.backoff_s = attempts, backoff_s

    def _retry(self, call):
        for attempt in range(self.attempts):
            try:
                return call()
            except NotFound:
                raise
            except Exception:
                if attempt == self.attempts - 1:
                    raise
                time.sleep(self.backoff_s * 2 ** attempt)

    @staticmethod
    def _ticker(symbol: str):
        import yfinance as yf
        return yf.Ticker(symbol)

    def url(self, symbol: str, page: str = "") -> str:
        return f"https://finance.yahoo.com/quote/{symbol}/{page + '/' if page else ''}"

    def info(self, symbol: str) -> dict:
        def call():
            t = self._ticker(symbol)
            raw = t.info or {}
            out = {k: raw[k] for k in INFO_KEYS if raw.get(k) is not None}
            if number(out.get("currentPrice")) is None and number(out.get("regularMarketPrice")) is None:
                try:
                    closes = t.history(period="5d")["Close"].dropna()
                    out["regularMarketPrice"] = float(closes.iloc[-1])
                    out["regularMarketTime"] = closes.index[-1].timestamp()
                except Exception:
                    pass
            if not out.get("quoteType") and out.get("regularMarketPrice") is None:
                raise NotFound(f"Yahoo has no data for {symbol}. Check the ticker and the market.")
            return out
        return self._retry(call)

    def statements(self, symbol: str) -> dict:
        def call():
            t = self._ticker(symbol)
            out = {k: _frame_to_json(getattr(t, attr)) for k, attr in STATEMENTS.items()}
            if not any(out.values()):
                raise ValueError(f"Yahoo returned no financial statements for {symbol}")
            return out
        return self._retry(call)

    def forward_eps(self, symbol: str) -> dict:
        """Consensus EPS for the next fiscal year, with the currency it is stated in."""
        def call():
            df = self._ticker(symbol).earnings_estimate
            if df is None or df.empty or "+1y" not in df.index:
                return {}
            row = df.loc["+1y"]
            return {"eps": number(row.get("avg")), "currency": str(row.get("currency") or ""),
                    "analysts": number(row.get("numberOfAnalysts"))}
        return self._retry(call)

    def fx(self, src: str, dst: str) -> dict:
        def call():
            hist = self._ticker(f"{src}{dst}=X").history(period="5d", interval="1d")
            closes = hist["Close"].dropna() if not hist.empty else []
            if not len(closes):
                raise ValueError(f"Yahoo returned no {src}/{dst} exchange rate")
            return {"rate": float(closes.iloc[-1]), "as_of": closes.index[-1].isoformat()}
        return self._retry(call)

    def search(self, text: str) -> list[dict]:
        def call():
            import yfinance as yf
            quotes = yf.Search(text, max_results=8, news_count=0, lists_count=0).quotes
            return [{"symbol": q["symbol"], "name": q.get("longname") or q.get("shortname") or "",
                     "exchange": q.get("exchDisp") or ""}
                    for q in quotes if q.get("quoteType") == "EQUITY" and q.get("symbol")]
        return self._retry(call)


def iso(epoch) -> str:
    epoch = number(epoch)
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if epoch else ""
