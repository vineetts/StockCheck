"""Hype-check triggers (SPEC §6.11). The hype tests themselves need the hype agent (Phase 3);
Phase 1 computes the code-only trigger conditions, which also feed the MoS "sentiment
elevated" factor, and the negative-sentiment reminder (§6.10.1)."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.core.methods.catalogue import MethodResult
from app.core.methods.multiples import FairMultiples
from app.core.metrics import Metrics
from app.data.company import CompanyData


@dataclass
class HypeTriggers:
    triggered: bool
    reasons: list[str] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)
    negative_sentiment: str | None = None


def hype_triggers(co: CompanyData, m: Metrics, fair: FairMultiples, methods: dict[str, MethodResult],
                  cfg: dict) -> HypeTriggers:
    hc = cfg["hype"]
    reasons, checked = [], []
    p = co.price.value
    if p and co.high_52w.ok and co.return_6m.ok:
        near = p >= hc["near_high"] * co.high_52w.value
        checked.append(f"price {p / co.high_52w.value:.0%} of 52-week high, 6-month return {co.return_6m.value:+.0%}")
        if near and co.return_6m.value >= hc["six_month_return"]:
            reasons.append(f"Price is within {1 - hc['near_high']:.0%} of its 52-week high after a "
                           f"{co.return_6m.value:+.0%} six-month run.")
    eps = m["eps"]
    pairs = [("pe", eps, "trailing P/E"), ("fwd_pe", co.forward_eps, "forward P/E")]
    for key, e, label in pairs:
        if fair.source.get(key) != "peers" or not p or not e.ok or e.value <= 0:
            continue
        own = p / e.value
        peer = fair.get(key).value
        checked.append(f"{label} {own:.1f}x vs peer median {peer:.1f}x")
        if own >= hc["multiple_vs_peer"] * peer:
            reasons.append(f"{label} of {own:.1f}x is at least {hc['multiple_vs_peer']:.0f}× the peer median {peer:.1f}x.")
    rev = methods.get("reverse_dcf")
    hist = m["fcf_cagr"] if m["fcf_cagr"].ok else m["rev_cagr"]
    if rev is not None and rev.value.ok and hist.ok:
        checked.append(f"implied growth {rev.value.value:.1%} vs historical {hist.value:.1%}")
        if rev.value.value >= hist.value + hc["implied_vs_hist_growth"]:
            reasons.append(f"The price implies {rev.value.value:.1%} growth a year, more than "
                           f"{hc['implied_vs_hist_growth'] * 100:.0f} pts above the historical {hist.value:.1%}.")
    neg = None
    dd = cfg["mos"]["negative_sentiment_drawdown"]
    if p and co.high_52w.ok and p <= (1 - dd) * co.high_52w.value:
        neg = (f"The price is {1 - p / co.high_52w.value:.0%} below its 52-week high. The margin of safety is "
               "unchanged: check whether the fall reflects real deterioration in the business.")
    return HypeTriggers(bool(reasons), reasons, checked, neg)
