"""Lifecycle phase detection (SPEC §6.3, with the two changes in DECISIONS.md, entry 4).

The five-phase framework is adapted from Brian Feroldi's Stock Simplifier
(stocksimplifier.com). The thresholds and rules are this tool's own.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.core.metrics import Metrics

PHASES = {
    1: {"name": "Startup", "value_from": "Product and market fit",
        "key_metric": "Revenue growth and cash runway",
        "judge_mgmt": "on execution: hitting milestones without heavy dilution",
        "value_note": "There are no reliable cash flows to discount, so only sales-based multiples carry information."},
    2: {"name": "Hyper Growth", "value_from": "Revenue growth",
        "key_metric": "Revenue growth with losses narrowing",
        "judge_mgmt": "on growth efficiency: how much revenue each dollar of losses buys",
        "value_note": "Earnings are negative by design, so price to sales and gross profit do the work. "
                      "The reverse DCF checks what the price assumes."},
    3: {"name": "Operating Leverage", "value_from": "Margin expansion",
        "key_metric": "Operating margin expanding",
        "judge_mgmt": "on scaling: costs growing slower than revenue",
        "value_note": "Earnings-based methods start to work, but trailing figures understate a fast-rising base."},
    4: {"name": "Capital Return", "value_from": "Dividends, buybacks and acquisitions",
        "key_metric": "Free cash flow and return on invested capital",
        "judge_mgmt": "on capital allocation: buybacks, dividends and acquisitions that earn their cost",
        "value_note": "Cash flows are large and predictable, so the DCF and earnings multiples are most reliable here."},
    5: {"name": "Decline", "value_from": "Asset value",
        "key_metric": "Balance sheet strength and asset value",
        "judge_mgmt": "on returning cash rather than defending a shrinking business",
        "value_note": "Cash-flow methods extrapolate falling earnings, so asset values and a wide margin of safety take over."},
}


@dataclass
class PhaseResult:
    phase: int | None
    detected: int | None
    confidence: str                 # normal, low, none
    reason: str
    signals: list[dict]
    overridden: bool = False


def classify(g: float | None, om: float | None, crr: float | None, om_trend: float | None,
             years: int, cfg: dict) -> tuple[int | None, str, str]:
    """(phase, confidence, reason) from revenue growth, operating margin and capital-return ratio."""
    p = cfg["phase"]
    if years < p["min_years"]:
        return None, "none", "There is not enough history to place this company."
    if g is None or om is None:
        what = " and ".join(n for n, x in (("revenue growth", g), ("operating margin", om)) if x is None)
        return None, "none", f"This company cannot be placed, because its {what} could not be measured."
    deep_loss = om < p["hyper_margin_floor"]
    if g < p["decline_growth"] and not deep_loss:
        phase, why = 5, "Revenue is shrinking."
    elif om < 0:
        if g >= p["hyper_growth"] and not deep_loss:
            phase, why = 2, "Revenue is growing fast while the company is still loss-making."
        elif g < p["decline_growth"]:
            phase, why = 1, "Revenue is shrinking, but the losses are so large next to sales that the business is not established yet."
        else:
            phase, why = 1, "The company is loss-making without the growth or scale of a hyper-growth business."
    elif g >= p["leverage_growth"]:
        phase, why = 3, "It is profitable and still growing fast."
    elif crr is not None and crr >= p["capital_return"]:
        phase, why = 4, "It is profitable and hands a large share of its cash back to shareholders."
    elif om_trend is not None and om_trend > p["leverage_margin_trend"]:
        phase, why = 3, "It is profitable, widening its margins, and reinvesting most of its cash."
    else:
        phase, why = 4, "It is profitable with mature growth, even though it returns little cash."
    near = (abs(g - p["hyper_growth"]) < p["near_growth"] or abs(om) < p["near_margin"]
            or (crr is not None and abs(crr - p["capital_return"]) < p["near_capital_return"]))
    if crr is None and om >= 0:
        near, why = True, why + " Capital returned could not be measured."
    return phase, "low" if near else "normal", why


def detect(m: Metrics, cfg: dict, override: int | None = None) -> PhaseResult:
    p = cfg["phase"]
    g, om, crr, trend = (m.v(k) for k in ("growth", "op_margin", "capital_return_ratio", "op_margin_trend"))
    years = int(m.v("history_years") or 0)
    detected, confidence, reason = classify(g, om, crr, trend, years, cfg)
    direction = "" if trend is None else ", rising" if trend > 0 else ", falling" if trend < 0 else ", flat"
    signals = [
        {"question": "Is revenue growing?", "yes": None if g is None else g > p["growing"], "figure": m["growth"],
         "text": f"{g:+.1%} a year over {years} reported years" if g is not None else "not available"},
        {"question": "Is it profitable?", "yes": None if om is None else om > 0, "figure": m["op_margin"],
         "text": f"operating margin {om:.1%}{direction}" if om is not None else "not available"},
        {"question": "Is it returning capital?", "yes": None if crr is None else crr >= p["returning"],
         "figure": m["capital_return_ratio"],
         "text": f"{crr:.0%} of operating cash flow paid out" if crr is not None else "not available"},
    ]
    return PhaseResult(override or detected, detected, "user" if override else confidence,
                       "You set this phase." if override else reason, signals, bool(override))
