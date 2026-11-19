"""DCF maths (from the prototype's valuation.py). Pure functions, no data access."""
from __future__ import annotations

import math


def project_fcf(fcf0: float, growth: float, years: int, terminal_growth: float, fade: bool = True):
    """Grow FCF for `years`. With fade, growth slides linearly from `growth` in year 1 to
    `terminal_growth` in the final year."""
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


def dcf(fcf0: float, growth: float, years: int, terminal_growth: float, discount: float,
        net_debt: float, shares: float, fade: bool = True) -> dict:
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
    return {"per_share": equity / shares, "ev": ev, "equity": equity, "flows": flows,
            "growth_rates": rates, "pv_flows": pv_flows, "terminal_value": terminal,
            "pv_terminal": pv_terminal, "terminal_share": pv_terminal / ev if ev else float("nan")}


def reverse_dcf(price: float, fcf0: float, years: int, terminal_growth: float, discount: float,
                net_debt: float, shares: float, fade: bool = True, lo: float = -0.5,
                hi: float = 1.0, iterations: int = 100) -> dict | None:
    """Early-years growth that makes the DCF equal today's price.
    Returns {"growth": g, "bound": None|"low"|"high"} or None if not solvable."""
    if fcf0 is None or fcf0 <= 0 or discount <= terminal_growth or not shares:
        return None

    def gap(g):
        return dcf(fcf0, g, years, terminal_growth, discount, net_debt, shares, fade)["per_share"] - price

    if gap(lo) > 0:
        return {"growth": lo, "bound": "low"}
    if gap(hi) < 0:
        return {"growth": hi, "bound": "high"}
    for _ in range(iterations):
        mid = (lo + hi) / 2
        if gap(mid) > 0:
            hi = mid
        else:
            lo = mid
    return {"growth": (lo + hi) / 2, "bound": None}


def implied_discount(price: float, fcf0: float, growth: float, years: int, terminal_growth: float,
                     net_debt: float, shares: float, fade: bool = True, hi: float = 1.0,
                     iterations: int = 200) -> dict | None:
    """Discount rate r > terminal growth that makes the DCF equal today's price (§6.6).
    DCF value falls as r rises. Returns {"rate": r, "bound": None|"low"|"high"} or None."""
    if fcf0 is None or fcf0 <= 0 or not shares or price is None or price <= 0:
        return None
    lo = terminal_growth + 1e-6

    def gap(r):
        return dcf(fcf0, growth, years, terminal_growth, r, net_debt, shares, fade)["per_share"] - price

    if gap(hi) > 0:
        return {"rate": hi, "bound": "high"}  # still worth more than price at the cap
    g_lo = gap(lo)
    if math.isfinite(g_lo) and g_lo < 0:
        return {"rate": lo, "bound": "low"}  # worth less than price even at the floor
    a, b = lo, hi
    for _ in range(iterations):
        mid = (a + b) / 2
        if gap(mid) > 0:
            a = mid
        else:
            b = mid
    return {"rate": (a + b) / 2, "bound": None}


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
