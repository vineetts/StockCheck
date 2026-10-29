"""Lifecycle phase detection (SPEC §6.3).

The five-phase framework is adapted from Brian Feroldi's Stock Simplifier
(stocksimplifier.com, "The 5 Phases of a Company Lifecycle"). Thresholds are this tool's own.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.core.metrics import Metrics
from app.data.provenance import Figure

PHASES = {
    1: {"name": "Startup", "value_from": "Product and market fit",
        "key_metric": "Revenue growth and cash runway",
        "judge_mgmt": "on execution: hitting milestones without heavy dilution"},
    2: {"name": "Hyper Growth", "value_from": "Revenue growth",
        "key_metric": "Revenue growth with losses narrowing",
        "judge_mgmt": "on growth efficiency: how much revenue each dollar of losses buys"},
    3: {"name": "Operating Leverage", "value_from": "Margin expansion",
        "key_metric": "Operating margin expanding",
        "judge_mgmt": "on scaling: costs growing slower than revenue"},
    4: {"name": "Capital Return", "value_from": "Dividends, buybacks and acquisitions",
        "key_metric": "Free cash flow and return on invested capital",
        "judge_mgmt": "on capital allocation: buybacks, dividends and acquisitions that earn their cost"},
    5: {"name": "Decline", "value_from": "Asset value",
        "key_metric": "Balance sheet strength and asset value",
        "judge_mgmt": "on returning cash rather than defending a shrinking business"},
}


@dataclass
class Signal:
    question: str
    answer: bool | None
    detail: str
    figure: Figure | None = None


@dataclass
class PhaseResult:
    detected: int | None
    phase: int | None  # final (override wins)
    confidence: str  # normal | low | none
    reason: str
    signals: list[Signal] = field(default_factory=list)
    overridden: bool = False
    rule: str = ""
    near: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return PHASES[self.phase]["name"] if self.phase else "Unknown"


def _pct(x):
    return "not available" if x is None else f"{x * 100:+.1f}%"


def detect_phase(m: Metrics, cfg: dict, override: int | None = None) -> PhaseResult:
    pc = cfg["phase"]
    gf = m["rev_cagr"] if m["rev_cagr"].ok else m["rev_growth_latest"]
    g = gf.value
    omf = m["op_margin_latest"]
    om = omf.value
    crrf = m["capital_return_ratio"]
    crr = crrf.value if crrf.ok else 0.0
    om_trend = m.val("op_margin_trend")
    years = int(m.val("years") or 0)

    g_label = "CAGR" if m["rev_cagr"].ok else "latest-year growth"
    signals = [
        Signal("Is revenue growing?", None if g is None else g > pc["growing_cagr"],
               f"{_pct(g)} a year ({g_label}, {years} years of history)" if g is not None else "no revenue history",
               gf),
        Signal("Is it profitable?", None if om is None else om > 0,
               (f"operating margin {om * 100:.1f}%" +
                (f", {'rising' if om_trend > 0 else 'falling'} {abs(om_trend) * 100:.1f} pts a year"
                 if om_trend is not None else "")) if om is not None else "no operating margin data", omf),
        Signal("Is it returning capital?", crr >= pc["returning_crr"] if crrf.ok else None,
               f"{crr * 100:.0f}% of operating cash flow paid out in dividends and buybacks"
               if crrf.ok else "not available (" + (crrf.reason or "") + ")", crrf),
    ]

    if years < pc["min_years"] or g is None or om is None:
        res = PhaseResult(None, override, "none",
                          f"Not enough history to place this company (needs {pc['min_years']}+ years of "
                          "revenue and operating income). Analysis is limited and the decision is never Buy.",
                          signals, overridden=override is not None, rule="insufficient history")
        return res

    near = []
    if abs(g - pc["hyper_g"]) < pc["confidence_band_g"]:
        near.append("revenue growth is close to the 10% hyper-growth / operating-leverage line")
    if abs(om) < pc["confidence_band_om"]:
        near.append("operating margin is close to break-even")
    if abs(crr - pc["capital_return_crr"]) < pc["confidence_band_crr"]:
        near.append("capital returned is close to the 40% capital-return line")

    if g < pc["decline_g"]:
        p, rule, why = 5, f"g < {pc['decline_g']:.0%}", "Revenue is shrinking."
    elif om < 0 and g >= pc["hyper_g"] and om >= pc["hyper_min_om"]:
        p, rule, why = 2, "om < 0, g ≥ 10%, om ≥ −40%", "Revenue is growing fast while the company is still loss-making."
    elif om < 0:
        p, rule, why = 1, "om < 0 otherwise", ("The company is loss-making without the growth or scale of a "
                                               "hyper-growth business.")
    elif crr >= pc["capital_return_crr"]:
        p, rule, why = 4, f"crr ≥ {pc['capital_return_crr']:.0%}", ("It is profitable and hands a large share "
                                                                    "of its cash back to shareholders.")
    elif g >= pc["hyper_g"] or (om_trend or 0) > pc["op_leverage_om_trend"]:
        p, rule, why = 3, "g ≥ 10% or op-margin trend > +1 pt/yr", ("It is profitable, still growing or "
                                                                     "widening margins, and reinvesting most of its cash.")
    else:
        p, rule, why = 4, "otherwise", "It is profitable with mature growth, even though it returns little cash."

    return PhaseResult(p, override if override is not None else p, "low" if near else "normal", why,
                       signals, overridden=override is not None and override != p, rule=rule, near=near)
