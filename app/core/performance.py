"""Portfolio performance from trade history (SPEC §19.3). Deterministic; no data access.

Sharesight-style return for any period [start, end], in the base currency (AUD):
  capital gain   = (V_end − V_start − buys + sells) in local currency, at the end-date FX rate
  currency gain  = the rest of the price-driven change in base currency (FX movement on capital held)
  dividends      = Σ units held before each ex-date × dividend per share, at the ex-date FX rate
  total return   = capital + currency + dividends
  return %       = money-weighted (XIRR) over the period's cash flows; annualised for periods of a
                   year or more, otherwise the return for the period itself.
Buys include brokerage (cost base); sells are net of brokerage. Values use each day's close,
carried forward over non-trading days. A holding with missing price or FX history is excluded
and listed, never estimated.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import pandas as pd

from app.data import registry
from app.data.history import MarketHistory
from app.data.trades import Trade

GROUPINGS = {"holding": "Holding", "market": "Market", "region": "Region", "sector": "Sector",
             "currency": "Currency", "type": "Type"}


@dataclass
class Flow:
    date: pd.Timestamp
    kind: str  # buy | sell | dividend
    symbol: str
    units: float  # split-adjusted
    local: float  # amount in the holding's currency (positive)
    base: float  # amount in base currency (positive)
    fx: float
    note: str = ""


@dataclass
class Holding:
    symbol: str
    currency: str
    units: pd.Series  # split-adjusted units held at each day's close
    close: pd.Series  # local close, carried forward
    fx: pd.Series  # local -> base, carried forward
    flows: list[Flow]
    group: dict[str, str]
    first_date: pd.Timestamp
    name: str = ""


@dataclass
class Portfolio:
    holdings: dict[str, Holding]
    excluded: dict[str, str]  # symbol -> reason
    calendar: pd.DatetimeIndex
    base: str
    today: pd.Timestamp


def _series(dates: list[str], vals: list[float], cal: pd.DatetimeIndex) -> pd.Series:
    s = pd.Series(vals, index=pd.to_datetime(dates), dtype=float)
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s.reindex(s.index.union(cal)).ffill().reindex(cal)


def split_factor(splits: dict[str, float], on: str) -> float:
    """Product of split ratios effective after the trade date (a trade on the split date is post-split)."""
    f = 1.0
    for d, r in splits.items():
        if d > on:
            f *= r
    return f


def _type_label(qt: str) -> str:
    q = (qt or "").upper()
    return {"EQUITY": "Stock", "ETF": "ETF", "MUTUALFUND": "Fund"}.get(q, q.title() if q else "Unknown")


def build_portfolio(trades: list[Trade], mh: MarketHistory, today: dt.date | None = None) -> Portfolio:
    today_ts = pd.Timestamp(today or dt.date.today())
    excluded: dict[str, str] = {}
    if not trades:
        return Portfolio({}, excluded, pd.DatetimeIndex([]), mh.base, today_ts)
    start = min(pd.Timestamp(t.trade_date) for t in trades) - pd.Timedelta(days=10)
    cal = pd.bdate_range(start, today_ts)
    fx_series = {}
    for ccy, h in mh.fx.items():
        if h.ok:
            fx_series[ccy] = _series(h.dates, h.close, cal)

    def fx_at(ccy: str, d: pd.Timestamp) -> float | None:
        if ccy == mh.base:
            return 1.0
        s = fx_series.get(ccy)
        if s is None:
            return None
        v = s.asof(d) if d >= s.index[0] else None
        return None if v is None or pd.isna(v) else float(v)

    holdings = {}
    by_sym: dict[str, list[Trade]] = {}
    for t in trades:
        by_sym.setdefault(t.symbol, []).append(t)
    for sym, ts in by_sym.items():
        h = mh.histories.get(sym)
        if h is None or not h.ok:
            excluded[sym] = f"price history not available ({h.error if h else 'not fetched'})"
            continue
        ccy = h.currency
        if ccy != mh.base and ccy not in fx_series:
            excluded[sym] = f"no {ccy}/{mh.base} FX history"
            continue
        close = _series(h.dates, h.close, cal)
        fx = fx_series.get(ccy, pd.Series(1.0, index=cal))
        delta = pd.Series(0.0, index=cal)
        flows: list[Flow] = []
        problem = None
        for t in sorted(ts, key=lambda t: (t.trade_date, t.side != "BUY")):
            d = pd.Timestamp(t.trade_date)
            if d > today_ts:
                problem = f"trade dated in the future ({t.trade_date})"
                break
            f = split_factor(h.splits, t.trade_date)
            adj_units = t.units * f
            gross = t.units * t.price
            amount_trade_ccy = gross + t.brokerage if t.side == "BUY" else gross - t.brokerage
            # base-currency amount: broker's FX if given, else that day's rate for the trade currency
            rate_trade = t.fx_rate if t.fx_rate else fx_at(t.currency, d)
            if rate_trade is None:
                problem = f"no {t.currency}/{mh.base} rate for {t.trade_date}"
                break
            base_amt = amount_trade_ccy * rate_trade
            local_rate = fx_at(ccy, d)
            if t.currency == ccy:
                local_amt = amount_trade_ccy
            elif local_rate:
                local_amt = base_amt / local_rate
            else:
                problem = f"no {ccy}/{mh.base} rate for {t.trade_date}"
                break
            i = cal.searchsorted(d)
            if i < len(cal):
                delta.iloc[i] += adj_units if t.side == "BUY" else -adj_units
            flows.append(Flow(d, t.side.lower(), sym, adj_units, local_amt, base_amt,
                              rate_trade, f"split-adjusted ×{f:g}" if f != 1 else ""))
        if problem is None:
            units = delta.cumsum()
            if (units < -1e-6).any():
                problem = "sells exceed units held (after share splits): check for a missing buy"
        if problem:
            excluded[sym] = problem
            continue
        for d_str, dps in h.dividends.items():
            d = pd.Timestamp(d_str)
            if d > today_ts or d < cal[0]:
                continue
            prev = units.asof(d - pd.Timedelta(days=1))
            if prev is None or pd.isna(prev) or prev <= 1e-9:
                continue
            rate = fx_at(ccy, d)
            amt = float(prev) * dps
            flows.append(Flow(d, "dividend", sym, float(prev), amt, amt * rate, rate, f"{dps:g} per share"))
        prof = mh.profiles.get(sym)
        market = registry.market_for_symbol(sym)
        group = {"holding": sym, "market": market.name, "region": market.region,
                 "sector": (prof.sector if prof and prof.sector else
                            ("ETF / fund" if prof and prof.quote_type in ("ETF", "MUTUALFUND") else "Unknown")),
                 "currency": ccy, "type": _type_label(prof.quote_type if prof else "")}
        holdings[sym] = Holding(sym, ccy, units, close, fx, sorted(flows, key=lambda f: f.date), group,
                                min(f.date for f in flows), prof.name if prof else sym)
    return Portfolio(holdings, excluded, cal, mh.base, today_ts)


# ---------------------------------------------------------------------- returns
def xirr(flows: list[tuple[pd.Timestamp, float]], low: float = -0.9999, high: float = 100.0,
         iterations: int = 300) -> float | None:
    """Annual rate r with Σ cf / (1+r)^(days/365) = 0. Investor view: money in negative, out positive."""
    flows = [(d, a) for d, a in flows if abs(a) > 1e-9]
    if len(flows) < 2 or all(a >= 0 for _, a in flows) or all(a <= 0 for _, a in flows):
        return None
    t0 = min(d for d, _ in flows)

    def npv(r):
        return sum(a / (1 + r) ** ((d - t0).days / 365.0) for d, a in flows)
    lo, hi = low, high
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo == 0:
        return lo
    if f_lo * f_hi > 0:
        return None
    for _ in range(iterations):
        mid = (lo + hi) / 2
        f_mid = npv(mid)
        if f_lo * f_mid <= 0:
            hi = mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2


@dataclass
class Perf:
    label: str
    start: pd.Timestamp
    end: pd.Timestamp
    value_start: float
    value_end: float
    buys: float
    sells: float
    capital: float
    currency: float
    dividends: float
    irr: float | None
    days: int
    annualised: bool
    holdings: list[str] = field(default_factory=list)

    @property
    def total(self) -> float:
        return self.capital + self.currency + self.dividends

    @property
    def return_pct(self) -> float | None:
        """Annualised money-weighted return for ≥ 1 year, else the period's own return."""
        if self.irr is None:
            return None
        if self.annualised:
            return self.irr
        return (1 + self.irr) ** (max(self.days, 1) / 365.0) - 1

    def component_pct(self, part: float) -> float | None:
        r = self.return_pct
        if r is None or abs(self.total) < 1e-9:
            return None
        return r * part / self.total


def _value(h: Holding, d: pd.Timestamp) -> tuple[float, float, float]:
    """(local value, base value, fx) at the close on or before d."""
    if len(h.units.index) == 0 or d < h.units.index[0]:
        return 0.0, 0.0, 1.0
    u = float(h.units.asof(d))
    if u <= 1e-12:
        fx = h.fx.asof(d)
        return 0.0, 0.0, float(fx) if not pd.isna(fx) else 1.0
    c, fx = h.close.asof(d), h.fx.asof(d)
    if pd.isna(c) or pd.isna(fx):
        return float("nan"), float("nan"), float("nan")
    return u * float(c), u * float(c) * float(fx), float(fx)


def performance(port: Portfolio, start: dt.date, end: dt.date, symbols: list[str] | None = None,
                label: str = "Portfolio", cfg: dict | None = None) -> Perf:
    pc = (cfg or {}).get("performance", {})
    a = pd.Timestamp(start)
    b = min(pd.Timestamp(end), port.today)
    before = a - pd.Timedelta(days=1)
    syms = [s for s in (symbols or list(port.holdings)) if s in port.holdings]
    vs = ve = buys = sells = cap = cur = div = 0.0
    cash: list[tuple[pd.Timestamp, float]] = []
    vs_total = 0.0
    for s in syms:
        h = port.holdings[s]
        vs_l, vs_b, fx_s = _value(h, before)
        ve_l, ve_b, fx_e = _value(h, b)
        if any(pd.isna(x) for x in (vs_l, ve_l)):
            continue
        fl = [f for f in h.flows if a <= f.date <= b]
        bl = sum(f.local for f in fl if f.kind == "buy")
        bb = sum(f.base for f in fl if f.kind == "buy")
        sl = sum(f.local for f in fl if f.kind == "sell")
        sb = sum(f.base for f in fl if f.kind == "sell")
        db = sum(f.base for f in fl if f.kind == "dividend")
        capital = (ve_l - vs_l - bl + sl) * fx_e
        price_total = ve_b - vs_b - bb + sb
        vs, ve, buys, sells = vs + vs_b, ve + ve_b, buys + bb, sells + sb
        cap, cur, div = cap + capital, cur + (price_total - capital), div + db
        vs_total += vs_b
        cash += [(f.date, -f.base if f.kind == "buy" else f.base) for f in fl]
    if vs_total > 1e-9:
        cash.append((before, -vs_total))
    cash.append((b, ve))
    first = min([d for d, x in cash if abs(x) > 1e-9] or [a])
    days = (b - max(first, before)).days
    irr = xirr(cash, pc.get("irr_low", -0.9999), pc.get("irr_high", 100.0), pc.get("irr_iterations", 300))
    return Perf(label, a, b, vs, ve, buys, sells, cap, cur, div, irr, days,
                days >= pc.get("annualise_min_days", 365), syms)


def breakdown(port: Portfolio, start: dt.date, end: dt.date, by: str, cfg: dict | None = None) -> list[Perf]:
    groups: dict[str, list[str]] = {}
    for s, h in port.holdings.items():
        groups.setdefault(h.group[by], []).append(s)
    out = [performance(port, start, end, syms, label=g, cfg=cfg) for g, syms in groups.items()]
    return sorted(out, key=lambda p: -p.value_end)


def value_series(port: Portfolio, start: dt.date, end: dt.date, symbols: list[str] | None = None) -> pd.DataFrame:
    """Daily market value, net amount invested (buys − sells, cumulative) and cumulative dividends, in base."""
    syms = [s for s in (symbols or list(port.holdings)) if s in port.holdings]
    a, b = pd.Timestamp(start), min(pd.Timestamp(end), port.today)
    cal = port.calendar[(port.calendar >= a) & (port.calendar <= b)]
    if len(cal) == 0 or not syms:
        return pd.DataFrame(columns=["date", "value", "invested", "dividends"])
    value = pd.Series(0.0, index=cal)
    invested = pd.Series(0.0, index=port.calendar)
    dividends = pd.Series(0.0, index=port.calendar)
    for s in syms:
        h = port.holdings[s]
        value = value.add((h.units * h.close * h.fx).reindex(cal).fillna(0.0), fill_value=0.0)
        for f in h.flows:
            i = port.calendar.searchsorted(f.date)
            if i >= len(port.calendar):
                continue
            if f.kind == "buy":
                invested.iloc[i] += f.base
            elif f.kind == "sell":
                invested.iloc[i] -= f.base
            else:
                dividends.iloc[i] += f.base
    return pd.DataFrame({"date": cal, "value": value.values,
                         "invested": invested.cumsum().reindex(cal).values,
                         "dividends": dividends.cumsum().reindex(cal).values})


# ---------------------------------------------------------------------- periods
def fy_bounds(fy: int, start_month: int = 7) -> tuple[dt.date, dt.date]:
    """FY2025 with a July start = 1 Jul 2024 – 30 Jun 2025."""
    if start_month == 1:
        return dt.date(fy, 1, 1), dt.date(fy, 12, 31)
    s = dt.date(fy - 1, start_month, 1)
    e = dt.date(fy, start_month, 1) - dt.timedelta(days=1)
    return s, e


def fy_of(d: dt.date, start_month: int = 7) -> int:
    return d.year + 1 if start_month != 1 and d.month >= start_month else d.year


def financial_years(first: dt.date, today: dt.date, start_month: int = 7) -> list[int]:
    return list(range(fy_of(today, start_month), fy_of(first, start_month) - 1, -1))


def preset(name: str, first: dt.date, today: dt.date, start_month: int = 7) -> tuple[dt.date, dt.date]:
    if name == "Since first trade":
        return first, today
    if name == "This FY":
        return fy_bounds(fy_of(today, start_month), start_month)[0], today
    if name == "Year to date":
        return dt.date(today.year, 1, 1), today
    months = {"1 month": 1, "3 months": 3, "6 months": 6, "1 year": 12, "3 years": 36, "5 years": 60}[name]
    s = (pd.Timestamp(today) - pd.DateOffset(months=months)).date()
    return max(s, first), today


PRESETS = ["Since first trade", "This FY", "Year to date", "1 month", "3 months", "6 months", "1 year", "3 years",
           "5 years"]
