"""Synthetic companies in the provider's raw JSON shape. All figures are invented."""
from __future__ import annotations

import copy
from datetime import datetime, timezone

from app.data.provenance import number
from app.data.yahoo import NotFound

NOW = datetime(2026, 3, 4, 17, 0, tzinfo=timezone.utc)          # a Wednesday, US market open
M = 1e6


def years(values, end="12-31", latest=2025):
    """{period: value}, first value newest; None leaves a gap."""
    return {f"{latest - i}-{end}": v for i, v in enumerate(values) if v is not None}


def make(symbol, *, price=50.0, shares=100 * M, rev, op=None, ni=None, gp=None, ebitda=None, interest=None, pretax=None,
         tax=None, ocf=None, capex=None, fcf=None, da=None, sbc=None, div=None, buy=None, debt=None, cash=None,
         equity=None, leases=None, share_hist=None, ca=None, cl=None, sector="Technology", industry="Consumer Electronics",
         ccy="USD", fin=None, end="12-31", info=None, forward=None):
    rows = lambda pairs: {label: years([None if v is None else v * M for v in vals], end)
                          for label, vals in pairs.items() if vals is not None}
    statements = {
        "income": rows({"Total Revenue": rev, "Gross Profit": gp, "Operating Income": op, "Net Income": ni,
                        "Net Income Common Stockholders": ni, "EBITDA": ebitda, "Interest Expense": interest,
                        "Pretax Income": pretax, "Tax Provision": tax}),
        "cashflow": rows({"Operating Cash Flow": ocf, "Capital Expenditure": capex, "Free Cash Flow": fcf,
                          "Depreciation And Amortization": da, "Stock Based Compensation": sbc,
                          "Cash Dividends Paid": div, "Repurchase Of Capital Stock": buy}),
        "balance": rows({"Total Debt": debt, "Cash Cash Equivalents And Short Term Investments": cash,
                         "Common Stock Equity": equity, "Capital Lease Obligations": leases, "Current Assets": ca,
                         "Current Liabilities": cl, "Ordinary Shares Number": share_hist}),
    }
    base = {"quoteType": "EQUITY", "longName": f"{symbol} Test Co", "sector": sector, "industry": industry,
            "currency": ccy, "financialCurrency": fin or ccy, "currentPrice": price,
            "regularMarketTime": NOW.timestamp(), "impliedSharesOutstanding": shares, "beta": 1.0,
            "heldPercentInsiders": 0.06,
            "fiftyTwoWeekHigh": price * 1.1 if price else None, "longBusinessSummary": "An invented company."}
    base.update(info or {})
    return {"info": {k: v for k, v in base.items() if v is not None}, "statements": statements, "forward": forward or {}}


MATURE = dict(rev=[1080, 1050, 1020, 1000], gp=[540, 520, 505, 490], op=[216, 208, 200, 195], ni=[150, 145, 140, 135],
              pretax=[200, 193, 187, 180], tax=[50, 48, 47, 45], ebitda=[260, 250, 240, 235], interest=[10, 10, 10, 10],
              ocf=[200, 190, 185, 180], capex=[-40, -40, -40, -40], fcf=[160, 150, 145, 140], da=[44, 42, 40, 40],
              sbc=[10, 10, 10, 10], div=[-60, -57, -55, -52], buy=[-40, -40, -40, -40], debt=[200, 210, 220, 230],
              cash=[100, 90, 80, 80], equity=[800, 760, 720, 690], share_hist=[100, 101, 102, 103], ca=[400, 380, 370, 360],
              cl=[200, 200, 200, 200])

COMPANIES = {
    "MATR": make("MATR", price=15.0, **MATURE, forward={"eps": 1.6, "currency": "USD"}),
    "STRT": make("STRT", price=8.0, rev=[40, 28, 18, 10], gp=[20, 13, 8, 4], op=[-60, -50, -40, -30], ni=[-58, -49, -39, -29],
                 ebitda=[-55, -46, -37, -28], ocf=[-50, -42, -35, -25], capex=[-5, -5, -4, -3], fcf=[-55, -47, -39, -28],
                 debt=[0, 0, 0, 0], cash=[220, 270, 150, 100], equity=[230, 280, 160, 110], sbc=[8, 6, 4, 2],
                 share_hist=[100, 96, 90, 85], da=[5, 4, 3, 2]),
    "HYPR": make("HYPR", price=40.0, industry="Software - Application", rev=[900, 650, 450, 300], gp=[670, 475, 320, 205],
                 op=[-90, -100, -95, -80], ni=[-85, -96, -92, -78], ebitda=[-60, -75, -75, -65], ocf=[40, 5, -20, -30],
                 capex=[-20, -15, -12, -10], fcf=[20, -10, -32, -40], debt=[50, 50, 50, 0], cash=[500, 480, 470, 480],
                 equity=[700, 680, 660, 650], sbc=[80, 65, 50, 40], share_hist=[100, 97, 94, 91], da=[30, 25, 20, 15]),
    "LEVR": make("LEVR", price=30.0, rev=[1500, 1250, 1040, 870], gp=[900, 740, 604, 496], op=[300, 215, 150, 104],
                 ni=[225, 160, 110, 75], pretax=[300, 213, 147, 100], tax=[75, 53, 37, 25], ebitda=[350, 260, 190, 140],
                 interest=[5, 5, 5, 5], ocf=[320, 240, 180, 130], capex=[-60, -55, -50, -45], fcf=[260, 185, 130, 85],
                 debt=[100, 100, 100, 100], cash=[400, 300, 200, 150], equity=[1000, 800, 640, 530], sbc=[60, 50, 40, 35],
                 share_hist=[100, 100, 100, 100], div=[0, 0, 0, 0], buy=[-20, -10, 0, 0], da=[50, 45, 40, 36]),
    "DECL": make("DECL", price=6.0, rev=[800, 880, 960, 1050], gp=[240, 273, 307, 347], op=[40, 53, 67, 84], ni=[25, 35, 46, 60],
                 pretax=[33, 46, 61, 80], tax=[8, 11, 15, 20], ebitda=[80, 95, 110, 130], interest=[4, 4, 5, 5],
                 ocf=[90, 100, 110, 120], capex=[-20, -22, -25, -30], fcf=[70, 78, 85, 90], debt=[60, 80, 100, 120],
                 cash=[150, 140, 130, 120], equity=[1100, 1110, 1120, 1130], share_hist=[100, 102, 104, 106],
                 div=[-20, -20, -20, -20], buy=[-15, -15, -15, -15], ca=[500, 510, 520, 530], cl=[250, 250, 250, 250],
                 sbc=[4, 4, 4, 4], da=[40, 42, 43, 46]),
    "BANK": make("BANK", price=20.0, sector="Financial Services", industry="Banks - Regional", rev=[1000, 960, 930, 900],
                 ni=[300, 285, 280, 270], pretax=[400, 380, 373, 360], tax=[100, 95, 93, 90], ocf=[-500, 700, 200, 350],
                 fcf=[-520, 680, 180, 330], debt=[3000, 2900, 2800, 2700], cash=[1500, 1400, 1300, 1200],
                 equity=[2500, 2400, 2300, 2200], share_hist=[100, 100, 100, 100], div=[-120, -115, -110, -105]),
    "REIT": make("REIT", price=25.0, sector="Real Estate", industry="REIT - Retail", rev=[500, 485, 470, 455],
                 gp=[350, 340, 330, 320], op=[180, 175, 170, 165], ni=[90, 88, 85, 82], ebitda=[320, 312, 304, 296],
                 interest=[80, 78, 75, 72], ocf=[230, 225, 220, 215], capex=[-150, -150, -150, -150], fcf=[80, 75, 70, 65],
                 da=[140, 137, 134, 131], div=[-160, -155, -150, -145], debt=[2000, 1950, 1900, 1850], cash=[50, 50, 50, 50],
                 equity=[2200, 2180, 2160, 2140], share_hist=[100, 99, 98, 97]),
    "MINE.AX": make("MINE.AX", price=12.0, sector="Basic Materials", industry="Other Industrial Metals & Mining", ccy="AUD",
                    fin="USD", end="06-30", rev=[900, 1100, 1400, 850], gp=[450, 620, 900, 430], op=[250, 420, 700, 240],
                    ni=[170, 290, 490, 165], pretax=[240, 410, 690, 230], tax=[72, 123, 207, 69], ebitda=[350, 520, 790, 330],
                    interest=[12, 12, 12, 12], ocf=[300, 420, 620, 290], capex=[-120, -120, -110, -100],
                    fcf=[180, 300, 510, 190], da=[100, 100, 90, 90], div=[-100, -170, -300, -90], debt=[300, 300, 300, 300],
                    cash=[250, 300, 350, 200], equity=[1500, 1450, 1350, 1150], share_hist=[100, 100, 100, 100]),
    "PENC.L": make("PENC.L", price=1500.0, ccy="GBp", fin="GBP", **MATURE),
    "NEWB": make("NEWB", price=10.0, rev=[100], gp=[50], op=[10], ni=[8], fcf=[6], ocf=[10], cash=[30], debt=[0], equity=[50]),
    "GAPS": make("GAPS", price=5.0, rev=[100, 95, 90, 88], info={"beta": None, "heldPercentInsiders": None, "sector": None,
                                                                 "industry": None, "fiftyTwoWeekHigh": None}),
    "NOPX": make("NOPX", price=None, **MATURE),
    "NOSH": make("NOSH", shares=None, **{**MATURE, "share_hist": None}),
    "PEERA": make("PEERA", price=20.0, **MATURE, info={"totalRevenue": 1000 * M, "grossMargins": 0.40, "ebitda": 200 * M,
                  "totalDebt": 100 * M, "totalCash": 100 * M, "freeCashflow": 100 * M, "bookValue": 999.0,
                  "netIncomeToCommon": 100 * M, "forwardEps": 1.25}),
    "PEERB": make("PEERB", price=30.0, **MATURE, info={"totalRevenue": 1000 * M, "grossMargins": 0.50, "ebitda": 300 * M,
                  "totalDebt": 200 * M, "totalCash": 200 * M, "freeCashflow": -50 * M, "bookValue": 999.0,
                  "netIncomeToCommon": 200 * M, "forwardEps": 2.0}),
}


class FakeProvider:
    """Stands in for Yahoo. `fail` names methods that raise, as if the source were down."""
    name = "Yahoo Finance"

    def __init__(self, companies=None, rates=None):
        self.companies = copy.deepcopy(companies or COMPANIES)     # tests may edit their own copy
        self.rates = rates or {"USDAUD": 1.5}
        self.fail: set[str] = set()
        self.calls: list[tuple] = []

    def _call(self, method, *args):
        self.calls.append((method, *args))
        if method in self.fail:
            raise ConnectionError(f"{method} is down")

    def _get(self, symbol):
        if symbol not in self.companies:
            raise NotFound(f"Yahoo has no data for {symbol}. Check the ticker and the market.")
        return self.companies[symbol]

    def info(self, symbol):
        self._call("info", symbol)
        return dict(self._get(symbol)["info"])

    def statements(self, symbol):
        self._call("statements", symbol)
        return self._get(symbol)["statements"]

    def forward_eps(self, symbol):
        self._call("forward_eps", symbol)
        return self._get(symbol)["forward"]

    def fx(self, src, dst):
        self._call("fx", src, dst)
        assert number(self.rates[src + dst])
        return {"rate": self.rates[src + dst], "as_of": "2026-03-04"}

    def search(self, text):
        self._call("search", text)
        return [{"symbol": s, "name": c["info"]["longName"], "exchange": "Test"} for s, c in self.companies.items()
                if text.lower() in c["info"]["longName"].lower()]

    def url(self, symbol, page=""):
        return f"https://example.test/{symbol}/{page}"
