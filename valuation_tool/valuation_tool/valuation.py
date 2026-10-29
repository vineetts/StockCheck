"""Valuation maths. No data fetching here, so every function is easy to test."""
from __future__ import annotations

import math
from statistics import median


def _ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


# ---------------------------------------------------------------- discount rate
def capm(rf: float, beta: float, erp: float) -> float:
    """Cost of equity = risk-free rate + beta x equity risk premium."""
    return rf + beta * erp


def wacc(ke: float, kd: float, tax: float, equity_value: float | None, debt: float | None) -> float:
    """Weighted average cost of capital, using market value of equity and book debt."""
    if not _ok(equity_value) or not _ok(debt) or debt <= 0 or equity_value <= 0:
        return ke
    total = equity_value + debt
    return equity_value / total * ke + debt / total * kd * (1 - tax)


def cagr(series_newest_first: list[float]) -> float | None:
    """Compound growth from the oldest to the newest value (both must be positive)."""
    s = [x for x in series_newest_first if _ok(x)]
    if len(s) < 2 or s[0] <= 0 or s[-1] <= 0:
        return None
    return (s[0] / s[-1]) ** (1 / (len(s) - 1)) - 1


# ---------------------------------------------------------------- DCF
def project_fcf(fcf0, growth, years, terminal_growth, fade=True):
    """Grow FCF for `years`. With fade, growth slides linearly from `growth` in
    year 1 to `terminal_growth` in the final year."""
    flows, rates, fcf = [], [], fcf0
    for t in range(1, years + 1):
        if fade and years > 1:
            g = growth - (growth - terminal_growth) * (t - 1) / (years - 1)
        else:
            g = growth
        fcf *= 1 + g
        flows.append(fcf)
        rates.append(g)
    return flows, rates


def dcf(fcf0, growth, years, terminal_growth, discount, net_debt, shares, fade=True) -> dict:
    """Two-stage DCF on free cash flow. Returns value per share and workings."""
    if discount <= terminal_growth:
        raise ValueError("Discount rate must be higher than terminal growth.")
    if not shares or shares <= 0:
        raise ValueError("Share count is missing.")
    flows, rates = project_fcf(fcf0, growth, years, terminal_growth, fade)
    pv_flows = [f / (1 + discount) ** t for t, f in enumerate(flows, start=1)]
    terminal = flows[-1] * (1 + terminal_growth) / (discount - terminal_growth)
    pv_terminal = terminal / (1 + discount) ** years
    ev = sum(pv_flows) + pv_terminal
    equity = ev - net_debt
    return {
        "per_share": equity / shares,
        "ev": ev,
        "equity": equity,
        "flows": flows,
        "growth_rates": rates,
        "pv_flows": pv_flows,
        "pv_terminal": pv_terminal,
        "terminal_share": pv_terminal / ev if ev else float("nan"),
    }


def reverse_dcf(price, fcf0, years, terminal_growth, discount, net_debt, shares,
                fade=True, lo=-0.5, hi=1.0) -> dict | None:
    """Find the early-years growth rate that makes the DCF equal today's price.
    Returns {"growth": g, "bound": None|"low"|"high"} or None if not solvable."""
    if not _ok(fcf0) or fcf0 <= 0 or discount <= terminal_growth:
        return None

    def gap(g):
        return dcf(fcf0, g, years, terminal_growth, discount, net_debt, shares, fade)["per_share"] - price

    if gap(lo) > 0:
        return {"growth": lo, "bound": "low"}
    if gap(hi) < 0:
        return {"growth": hi, "bound": "high"}
    for _ in range(100):
        mid = (lo + hi) / 2
        if gap(mid) > 0:
            hi = mid
        else:
            lo = mid
    return {"growth": (lo + hi) / 2, "bound": None}


def sensitivity(fcf0, growth, years, terminal_growth, discount, net_debt, shares, fade=True,
                d_steps=(-0.02, -0.01, 0.0, 0.01, 0.02),
                g_steps=(-0.01, -0.005, 0.0, 0.005, 0.01)) -> dict:
    """Value per share across discount-rate (rows) and terminal-growth (columns) changes."""
    grid = {}
    for dd in d_steps:
        r = discount + dd
        row = {}
        for dg in g_steps:
            tg = terminal_growth + dg
            row[tg] = (dcf(fcf0, growth, years, tg, r, net_debt, shares, fade)["per_share"]
                       if r > tg else float("nan"))
        grid[r] = row
    return grid


# ---------------------------------------------------------------- other methods
def graham_number(eps, bvps) -> float | None:
    """Benjamin Graham's ceiling price for a defensive investor: sqrt(22.5 x EPS x BVPS)."""
    if _ok(eps) and _ok(bvps) and eps > 0 and bvps > 0:
        return math.sqrt(22.5 * eps * bvps)
    return None


def multiple_values(eps, bvps, ebitda, net_debt, shares, pe, pb, ev_ebitda,
                    revenue=None, gross_profit=None, ps=None, pgp=None) -> dict:
    """Fair value per share implied by target multiples."""
    out = {"P/E": None, "P/B": None, "EV/EBITDA": None, "P/S": None, "P/GP": None}
    if _ok(eps) and eps > 0 and _ok(pe) and pe > 0:
        out["P/E"] = eps * pe
    if _ok(bvps) and bvps > 0 and _ok(pb) and pb > 0:
        out["P/B"] = bvps * pb
    if _ok(ebitda) and ebitda > 0 and _ok(ev_ebitda) and ev_ebitda > 0 and shares:
        value = (ebitda * ev_ebitda - (net_debt or 0)) / shares
        out["EV/EBITDA"] = value if value > 0 else None
    if _ok(revenue) and revenue > 0 and _ok(ps) and ps > 0 and shares:
        out["P/S"] = revenue * ps / shares
    if _ok(gross_profit) and gross_profit > 0 and _ok(pgp) and pgp > 0 and shares:
        out["P/GP"] = gross_profit * pgp / shares
    return out


def clean_median(values, max_value) -> float | None:
    """Median of positive, finite values below a sanity cap (drops outliers like P/E 900)."""
    v = [x for x in values if _ok(x) and 0 < x < max_value]
    return median(v) if v else None


def blend(parts: dict) -> float | None:
    """Weighted average of {name: (value, weight)}, skipping missing values."""
    usable = [(v, w) for v, w in parts.values() if _ok(v) and w > 0]
    total = sum(w for _, w in usable)
    return sum(v * w for v, w in usable) / total if total else None


def verdict(fair, price, threshold) -> tuple[str, float | None]:
    """Under/over call: needs the gap to exceed the margin-of-safety threshold."""
    if not _ok(fair) or not _ok(price) or price <= 0:
        return "Not enough data", None
    upside = fair / price - 1
    if upside >= threshold:
        return "Undervalued", upside
    if upside <= -threshold:
        return "Overvalued", upside
    return "Fairly valued", upside
