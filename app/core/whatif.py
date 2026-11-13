"""What-if positions (SPEC §19.4).

Past → today (or a chosen sell date): a hypothetical purchase at that day's close, no brokerage,
run through the same performance engine as real trades, with real prices, dividends and FX.

Beyond today: bear / base / bull scenarios. They are assumptions, not forecasts (SPEC §1: the
tool does not predict prices):
  base  = compounding at the stock's CAPM cost of equity (rf + β × ERP, from the market registry
          and Yahoo beta): the return the valuation engine already treats as "required"
  bear / bull = the 10th / 90th percentile of a log-normal spread around the base, using the
          stock's realised volatility over the last year.
Each of the three annual returns can be overridden by the user, and then compounds directly.
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field
from statistics import NormalDist, pstdev

import pandas as pd

from app.core.performance import Perf, Portfolio, build_portfolio, performance, split_factor, value_series
from app.data import registry
from app.data.history import MarketHistory
from app.data.trades import Trade
from app.store.trades import WhatIf


@dataclass
class Scenario:
    name: str  # Bear | Base | Bull
    annual_return: float | None  # None when the band comes from volatility, not a single rate
    end_value: float
    path: list[tuple[dt.date, float]]
    basis: str


@dataclass
class WhatIfResult:
    whatif: WhatIf
    ok: bool
    reason: str = ""
    units: float | None = None  # actual units on the purchase date
    buy_price: float | None = None  # local currency, actual (not split-adjusted)
    currency: str = ""
    perf: Perf | None = None
    series: pd.DataFrame | None = None
    portfolio: Portfolio | None = None
    scenarios: list[Scenario] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)


def _close_on(dates: list[str], close: list[float], d: str) -> tuple[str, float] | None:
    """Close on d, or the last close before it."""
    best = None
    for ds, c in zip(dates, close):
        if ds <= d:
            best = (ds, c)
        else:
            break
    return best


def _fx_on(mh: MarketHistory, ccy: str, d: str) -> float | None:
    if ccy == mh.base:
        return 1.0
    h = mh.fx.get(ccy)
    if h is None or not h.ok:
        return None
    hit = _close_on(h.dates, h.close, d)
    return hit[1] if hit else None


def to_trades(w: WhatIf, mh: MarketHistory, today: dt.date) -> tuple[list[Trade], dict] | tuple[None, str]:
    h = mh.histories.get(w.symbol)
    if h is None or not h.ok:
        return None, f"price history not available ({h.error if h else 'not fetched'})"
    if w.buy_date > today.isoformat():
        return None, "the purchase date must be today or earlier (use a projection date for the future)"
    hit = _close_on(h.dates, h.close, w.buy_date)
    if hit is None:
        return None, f"no price on or before {w.buy_date} (first price {h.dates[0]})"
    d_used, adj_close = hit
    f = split_factor(h.splits, w.buy_date)
    actual_price = adj_close * f
    fx = _fx_on(mh, h.currency, w.buy_date)
    if fx is None:
        return None, f"no {h.currency}/{mh.base} rate for {w.buy_date}"
    if w.units:
        units = float(w.units)
    elif w.amount:
        units = float(w.amount) / fx / actual_price
    else:
        return None, "enter an amount or a number of units"
    trades = [Trade(w.symbol, w.buy_date, "BUY", units, actual_price, 0.0, h.currency, fx, "what-if")]
    if w.sell_date and w.sell_date < today.isoformat():
        sh = _close_on(h.dates, h.close, w.sell_date)
        if sh is None or w.sell_date < w.buy_date:
            return None, "the sell date must be after the purchase date"
        sf = split_factor(h.splits, w.sell_date)
        trades.append(Trade(w.symbol, w.sell_date, "SELL", units * f / sf, sh[1] * sf, 0.0, h.currency,
                            _fx_on(mh, h.currency, w.sell_date), "what-if sale"))
    return trades, {"price_date": d_used, "price": actual_price, "units": units, "fx": fx}


def realised_volatility(close: list[float], days: int = 252) -> float | None:
    c = [x for x in close[-(days + 1):] if x and x > 0]
    rets = [math.log(b / a) for a, b in zip(c, c[1:])]
    return pstdev(rets) * math.sqrt(252) if len(rets) >= 20 else None


def capm_return(symbol: str, beta: float | None, cfg: dict) -> tuple[float, str]:
    m = registry.market_for_symbol(symbol)
    b = beta if beta is not None else cfg["valuation"]["beta_default"]
    src = "Yahoo beta" if beta is not None else "default beta"
    return m.rf + b * m.erp, f"rf {m.rf:.1%} + β {b:.2f} ({src}) × ERP {m.erp:.1%} ({m.name} defaults)"


def scenarios(v0: float, start: dt.date, end: dt.date, base_r: float, vol: float | None, cfg: dict,
              overrides: dict[str, float | None] | None = None) -> list[Scenario]:
    pc = cfg["performance"]
    o = overrides or {}
    years = (end - start).days / 365.0
    n = max(2, int(math.ceil(years * pc["scenario_points_per_year"])) + 1)
    times = [start + dt.timedelta(days=round(i * (end - start).days / (n - 1))) for i in range(n)]
    z_lo = NormalDist().inv_cdf(pc["scenario_low_quantile"])
    z_hi = NormalDist().inv_cdf(pc["scenario_high_quantile"])
    out = []
    for name, z in (("Bear", z_lo), ("Base", 0.0), ("Bull", z_hi)):
        r = o.get(name.lower())
        if r is None and name == "Base":
            r = base_r
        if r is not None:
            path = [(t, v0 * (1 + r) ** ((t - start).days / 365.0)) for t in times]
            basis = f"{r:+.1%} a year" + (" (your input)" if o.get(name.lower()) is not None else
                                          " (CAPM cost of equity)")
            out.append(Scenario(name, r, path[-1][1], path, basis))
        elif vol is not None:
            path = [(t, v0 * (1 + base_r) ** ((t - start).days / 365.0)
                     * math.exp(z * vol * math.sqrt((t - start).days / 365.0))) for t in times]
            q = pc["scenario_low_quantile"] if name == "Bear" else pc["scenario_high_quantile"]
            out.append(Scenario(name, None, path[-1][1], path,
                                f"{q:.0%} percentile around the base at {vol:.0%} annual volatility"))
    return out


def run_whatif(w: WhatIf, mh: MarketHistory, cfg: dict, today: dt.date | None = None) -> WhatIfResult:
    today = today or dt.date.today()
    trades, info = to_trades(w, mh, today)
    if trades is None:
        return WhatIfResult(w, False, info)
    port = build_portfolio(trades, mh, today)
    if w.symbol in port.excluded:
        return WhatIfResult(w, False, port.excluded[w.symbol])
    end = dt.date.fromisoformat(w.sell_date) if w.sell_date and w.sell_date < today.isoformat() else today
    perf = performance(port, dt.date.fromisoformat(w.buy_date), end, label=w.symbol, cfg=cfg)
    h = mh.histories[w.symbol]
    res = WhatIfResult(w, True, units=info["units"], buy_price=info["price"], currency=h.currency, perf=perf,
                       series=value_series(port, dt.date.fromisoformat(w.buy_date), end), portfolio=port)
    res.assumptions.append(f"Bought {info['units']:,.4f} units at the {info['price_date']} close of "
                           f"{info['price']:,.4f} {h.currency}, no brokerage"
                           + (f", FX {info['fx']:.4f} {h.currency}/{mh.base}" if h.currency != mh.base else ""))
    if w.projection_date and w.projection_date > today.isoformat():
        if end < today:
            res.assumptions.append("No projection: the what-if was sold before today.")
            return res
        base_r, why = capm_return(w.symbol, mh.profiles[w.symbol].beta if w.symbol in mh.profiles else None, cfg)
        vol = realised_volatility(h.close)
        res.scenarios = scenarios(perf.value_end, today, dt.date.fromisoformat(w.projection_date), base_r, vol, cfg,
                                  {"bear": w.bear, "base": w.base, "bull": w.bull})
        res.assumptions.append(f"Base return {base_r:.1%} a year: {why}." if w.base is None else
                               f"Base return {w.base:.1%} a year (your input).")
        if vol is not None:
            res.assumptions.append(f"Volatility {vol:.0%} a year, from daily closes over the last year.")
        elif w.bear is None or w.bull is None:
            res.assumptions.append("Bear/bull bands not available: not enough price history for volatility. "
                                   "Enter bear and bull returns to show them.")
        res.assumptions.append("Projections are assumptions, not forecasts. Values are in today's FX; "
                               "returns are total returns (price + dividends).")
    return res
