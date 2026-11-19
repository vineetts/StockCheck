"""Fake yfinance tickers with daily history (Close, Dividends, Stock Splits) for performance tests."""
from __future__ import annotations

import pandas as pd


class HistTicker:
    def __init__(self, symbol, closes: dict, dividends=None, splits=None, info=None, fail=False):
        """closes: {start_date: price} steps, applied on business days up to `end` in history()."""
        self.symbol = symbol
        self.steps = sorted(closes.items())
        self.dividends = dividends or {}
        self.splits = splits or {}
        self.info = info or {"currency": "AUD", "quoteType": "EQUITY"}
        self.fail = fail
        self.end = "2024-12-31"

    def history(self, start=None, end=None, period=None, auto_adjust=False, actions=True):
        if self.fail:
            raise ConnectionError("down")
        idx = pd.bdate_range(start or self.steps[0][0], end or self.end)
        close = []
        for d in idx:
            v = None
            for s, p in self.steps:
                if d >= pd.Timestamp(s):
                    v = p
            close.append(v)
        df = pd.DataFrame({"Close": close, "Dividends": 0.0, "Stock Splits": 0.0}, index=idx)
        for d, v in self.dividends.items():
            df.loc[pd.Timestamp(d), "Dividends"] = v
        for d, v in self.splits.items():
            df.loc[pd.Timestamp(d), "Stock Splits"] = v
        return df.dropna(subset=["Close"])


class Factory:
    def __init__(self, tickers):
        self.tickers = {t.symbol: t for t in tickers}

    def __call__(self, symbol):
        if symbol not in self.tickers:
            return HistTicker(symbol, {}, fail=True)
        return self.tickers[symbol]


def standard_tickers():
    return [
        HistTicker("AAA.AX", {"2023-12-01": 10.0, "2024-07-01": 12.0}, dividends={"2024-06-03": 0.50},
                   info={"currency": "AUD", "quoteType": "EQUITY", "sector": "Basic Materials", "beta": 1.0,
                         "longName": "AAA Mining"}),
        HistTicker("USS", {"2023-12-01": 100.0, "2024-07-01": 110.0},
                   info={"currency": "USD", "quoteType": "EQUITY", "sector": "Technology", "beta": 1.2,
                         "longName": "US Soft"}),
        HistTicker("USDAUD=X", {"2023-12-01": 1.50, "2024-07-01": 1.60}, info={"currency": "AUD"}),
        HistTicker("SPL.AX", {"2023-12-01": 100.0}, splits={"2024-03-01": 2.0},
                   info={"currency": "AUD", "quoteType": "ETF"}),
        HistTicker("GBX.L", {"2023-12-01": 500.0, "2024-07-01": 600.0},
                   info={"currency": "GBp", "quoteType": "EQUITY", "sector": "Energy"}),
        HistTicker("GBPAUD=X", {"2023-12-01": 2.0}, info={"currency": "AUD"}),
    ]
