"""A fake yfinance.Ticker for offline adapter tests (shapes match yfinance 1.x)."""
from __future__ import annotations

import pandas as pd

PERIODS = [pd.Timestamp("2025-06-30"), pd.Timestamp("2024-06-30"), pd.Timestamp("2023-06-30")]


def frame(rows: dict[str, list[float]], periods=None) -> pd.DataFrame:
    periods = periods or PERIODS
    return pd.DataFrame({p: [rows[r][i] if i < len(rows[r]) else None for r in rows]
                         for i, p in enumerate(periods)}, index=list(rows))


class FakeTicker:
    def __init__(self, symbol, info=None, income=None, cashflow=None, balance=None, closes=None,
                 fx_rate=None, fail=False):
        self.symbol = symbol
        self._info = info or {}
        self.income_stmt = frame(income) if income else pd.DataFrame()
        self.cashflow = frame(cashflow) if cashflow else pd.DataFrame()
        self.balance_sheet = frame(balance) if balance else pd.DataFrame()
        self._closes = closes or []
        self.fast_info = {"last_price": fx_rate} if fx_rate else {}
        self.fail = fail
        self.calls = 0

    @property
    def info(self):
        self.calls += 1
        if self.fail:
            raise ConnectionError("network down")
        return self._info

    def history(self, period="1y", auto_adjust=True):
        if self.fail:
            raise ConnectionError("network down")
        idx = pd.date_range(end="2026-10-28", periods=len(self._closes), freq="B")
        return pd.DataFrame({"Close": self._closes}, index=idx)


class FakeYahoo:
    """ticker_factory returning registered FakeTickers."""

    def __init__(self, tickers: dict[str, FakeTicker]):
        self.tickers = tickers
        self.requested: list[str] = []

    def __call__(self, symbol):
        self.requested.append(symbol)
        if symbol not in self.tickers:
            return FakeTicker(symbol)
        return self.tickers[symbol]


def us_company(symbol="ACME", price=50.0):
    return FakeTicker(
        symbol,
        info={"currentPrice": price, "currency": "USD", "financialCurrency": "USD", "sharesOutstanding": 1e8,
              "longName": "Acme Corp", "sector": "Technology", "industry": "Software—Application", "beta": 1.1,
              "heldPercentInsiders": 0.08, "forwardPE": 20.0, "quoteType": "EQUITY",
              "lastFiscalYearEnd": 1751241600},  # 2025-06-30
        income={"Total Revenue": [1000e6, 900e6, 800e6], "Gross Profit": [600e6, 520e6, 450e6],
                "Operating Income": [200e6, 160e6, 120e6], "Net Income Common Stockholders": [150e6, 120e6, 90e6],
                "EBITDA": [260e6, 210e6, 170e6], "Pretax Income": [190e6, 150e6, 110e6],
                "Tax Provision": [40e6, 30e6, 22e6], "Interest Expense": [10e6, 10e6, 10e6]},
        cashflow={"Operating Cash Flow": [220e6, 180e6, 140e6], "Capital Expenditure": [-40e6, -35e6, -30e6],
                  "Stock Based Compensation": [30e6, 28e6, 25e6], "Repurchase Of Capital Stock": [-20e6, -10e6, 0.0]},
        balance={"Total Debt": [300e6, 300e6, 300e6], "Capital Lease Obligations": [50e6, 50e6, 50e6],
                 "Cash Cash Equivalents And Short Term Investments": [400e6, 300e6, 250e6],
                 "Common Stock Equity": [900e6, 800e6, 700e6], "Ordinary Shares Number": [100e6, 101e6, 102e6]},
        closes=[40.0 + i * 0.04 for i in range(252)],
    )


def gbp_company(symbol="SHEL.L"):
    """Quoted in pence (GBp), reports in USD."""
    return FakeTicker(
        symbol,
        info={"currentPrice": 2500.0, "currency": "GBp", "financialCurrency": "USD", "sharesOutstanding": 6e9,
              "longName": "Shell plc", "sector": "Energy", "industry": "Oil & Gas Integrated",
              "fiftyTwoWeekHigh": 2900.0},
        income={"Total Revenue": [300e9, 320e9], "Operating Income": [40e9, 45e9],
                "Net Income Common Stockholders": [20e9, 25e9]},
        cashflow={"Operating Cash Flow": [50e9, 55e9], "Capital Expenditure": [-20e9, -22e9]},
        balance={"Ordinary Shares Number": [6e9, 6.3e9], "Total Debt": [70e9, 75e9],
                 "Cash Cash Equivalents And Short Term Investments": [35e9, 40e9]},
        closes=[2400.0 + i for i in range(252)],
    )
