"""Discounted cash flow, reverse DCF and expected return. Pure maths (SPEC §6.4, §6.6)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DcfInputs:
    fcf0: float
    growth: float
    years: int
    terminal_growth: float
    discount: float
    net_debt: float
    shares: float
    fade: bool = True

    def value(self, **changes) -> float:
        return dcf(**{**self.__dict__, **changes})["per_share"]


def project_fcf(fcf0, growth, years, terminal_growth, fade=True):
    """Grow FCF for `years`. With fade, growth slides linearly from `growth` in year 1
    to `terminal_growth` in the final year."""
    flows, rates, fcf = [], [], fcf0
    for t in range(years):
        g = growth - (growth - terminal_growth) * t / (years - 1) if fade and years > 1 else growth
        fcf *= 1 + g
        flows.append(fcf)
        rates.append(g)
    return flows, rates


def dcf(fcf0, growth, years, terminal_growth, discount, net_debt, shares, fade=True) -> dict:
    """Two-stage DCF on free cash flow. Returns value per share and workings."""
    if discount <= terminal_growth:
        raise ValueError("The discount rate must be higher than terminal growth.")
    if not shares or shares <= 0:
        raise ValueError("Share count is missing.")
    flows, rates = project_fcf(fcf0, growth, years, terminal_growth, fade)
    pv_flows = [f / (1 + discount) ** t for t, f in enumerate(flows, start=1)]
    pv_terminal = flows[-1] * (1 + terminal_growth) / (discount - terminal_growth) / (1 + discount) ** years
    ev = sum(pv_flows) + pv_terminal
    return {"per_share": (ev - net_debt) / shares, "ev": ev, "equity": ev - net_debt, "flows": flows,
            "growth_rates": rates, "pv_flows": pv_flows, "pv_terminal": pv_terminal,
            "terminal_share": pv_terminal / ev}


def _bisect(f, lo, hi, steps=100):
    """Root of a decreasing function with f(lo) > 0 > f(hi)."""
    for _ in range(steps):
        mid = (lo + hi) / 2
        if f(mid) > 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def reverse_dcf(x: DcfInputs, price: float, lo=-0.5, hi=1.0) -> tuple[float, str]:
    """(growth that makes the DCF equal the price, "" or "low"/"high" when outside the search range)."""
    if x.value(growth=lo) > price:
        return lo, "low"
    if x.value(growth=hi) < price:
        return hi, "high"
    return _bisect(lambda g: price - x.value(growth=g), lo, hi), ""


def expected_return(x: DcfInputs, price: float, hi=1.0) -> tuple[float, str]:
    """(discount rate that makes the DCF equal the price, "" or "high" when above the search range)."""
    lo = x.terminal_growth + 1e-6
    if x.value(discount=hi) > price:
        return hi, "high"
    return _bisect(lambda r: x.value(discount=r) - price, lo, hi), ""


def sensitivity(x: DcfInputs, d_steps, g_steps, min_spread=0.01) -> list[list[tuple[float, float, float | None]]]:
    """Rows of (discount rate, terminal growth, value per share or None).

    A discount rate barely above terminal growth gives a meaningless, near-infinite value.
    """
    rows = []
    for dd in d_steps:
        row = []
        for dg in g_steps:
            r, tg = x.discount + dd, x.terminal_growth + dg
            row.append((r, tg, x.value(discount=r, terminal_growth=tg) if r - tg >= min_spread - 1e-9 else None))
        rows.append(row)
    return rows
