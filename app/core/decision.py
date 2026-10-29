"""Fair value, margin of safety, valuation call and Buy / Watch / Pass (SPEC §6.10)."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.core.hype import HypeTriggers
from app.core.methods.catalogue import MethodResult
from app.core.metrics import Metrics
from app.core.scoring import AreaScore
from app.core.sector import SectorInfo
from app.core.weights import MethodWeights
from app.data.provenance import Figure, calc, na
from app.data.registry import Market

KEY_INPUTS = ("revenue", "gross_profit", "operating_income", "net_income", "ocf", "fcf", "debt", "cash",
              "equity", "ebitda")


def blend_fair_value(methods: dict[str, MethodResult], weights: MethodWeights, ccy: str,
                     replace: dict[str, float] | None = None) -> Figure:
    """Weighted average of method values; `replace` swaps in values (sensitivity grid)."""
    parts = [(k, (replace or {}).get(k, methods[k].value.value), weights.weight(k))
             for k in methods if weights.weight(k) > 0 and methods[k].has_value]
    total = sum(w for _, _, w in parts)
    if not total:
        return na("fair value", weights.note or "no weighted method produced a value", unit=ccy)
    v = sum(val * w for _, val, w in parts) / total
    desc = ", ".join(f"{k} {w:.0f}%" for k, _, w in parts)
    return calc(v, "fair value", f"weighted blend: {desc}", [methods[k].value for k, _, _ in parts], unit=ccy)


@dataclass
class MosFactor:
    name: str
    delta: float
    applied: bool
    detail: str = ""


@dataclass
class Mos:
    value: float
    raw: float
    factors: list[MosFactor]
    reminders: list[str] = field(default_factory=list)


def required_mos(phase: int | None, sector: SectorInfo, market: Market, m: Metrics, areas: dict[str, AreaScore],
                 hype: HypeTriggers, cfg: dict, red_flags: int | None = None,
                 hype_verdict: str | None = None) -> Mos:
    mc = cfg["mos"]
    f: list[MosFactor] = []
    f.append(MosFactor("Phase 1 or 2", mc["phase_1_2"], phase in (1, 2), f"phase {phase or 'unknown'}"))
    f.append(MosFactor("Cyclical industry", mc["cyclical"], sector.cyclical, "industry classification"))
    f.append(MosFactor("Emerging market listing", mc["emerging"], market.emerging, market.name))
    nde = m["net_debt_ebitda"]
    f.append(MosFactor(f"ND/EBITDA > {mc['nd_ebitda_over']:.0f}×", mc["nd_ebitda"],
                       nde.ok and nde.value > mc["nd_ebitda_over"],
                       f"{nde.value:.1f}x" if nde.ok else "not available"))
    years = int(m.val("years") or 0)
    missing = [k for k in KEY_INPUTS if not m[k].ok]
    thin = years < mc["thin_years"] or len(missing) > mc["thin_max_na_inputs"]
    f.append(MosFactor("Thin data", mc["thin"], thin,
                       f"{years} years of history; key inputs not available: {', '.join(missing) or 'none'}"))
    if red_flags is None:
        f.append(MosFactor("Report red flags", 0.0, False, "not run: needs the report agent (Phase 3)"))
    else:
        f.append(MosFactor("Report red flags", min(mc["red_flag_each"] * red_flags, mc["red_flag_max"]),
                           red_flags > 0, f"{red_flags} QA-verified flags"))
    if hype_verdict is not None:
        f.append(MosFactor("Hype check: priced for perfection", mc["hype_perfection"],
                           hype_verdict == "Priced for perfection", hype_verdict))
    else:
        f.append(MosFactor("Hype not tested but sentiment signals elevated", mc["hype_sentiment"], hype.triggered,
                           "; ".join(hype.reasons) or "no hype trigger fired"))
    moat = areas.get("Moat")
    om_sd = m["op_margin_sd"]
    stable = ("any_loss_year" in m.flags and not m.flags["any_loss_year"] and om_sd.ok
              and om_sd.value < mc["wide_moat_om_sd"])
    wide = moat is not None and moat.final is not None and moat.final >= mc["wide_moat_area"] and stable
    f.append(MosFactor("Wide moat and stable earnings", mc["wide_moat"], wide,
                       f"Moat {moat.final:.1f}" if moat and moat.final is not None else "Moat not scored"))
    raw = mc["base"] + sum(x.delta for x in f if x.applied)
    reminders = [hype.negative_sentiment] if hype.negative_sentiment else []
    return Mos(min(max(raw, mc["min"]), mc["max"]), raw, f, reminders)


@dataclass
class ValuationCall:
    label: str  # Undervalued | Fairly valued | Overvalued | Not enough data
    gap: Figure
    score: Figure


def valuation_call(fair: Figure, price: Figure, mos: float, cfg: dict) -> ValuationCall:
    span = cfg["decision"]["valuation_span"]
    if not fair.ok or not price.ok or price.value <= 0:
        why = fair.reason if not fair.ok else "price not available"
        return ValuationCall("Not enough data", na("gap to fair value", why, unit="pct"),
                             na("valuation score", why, unit="score"))
    gap = fair.value / price.value - 1
    label = "Undervalued" if gap >= mos else "Overvalued" if gap <= -mos else "Fairly valued"
    g = calc(gap, "gap to fair value", "fair value ÷ price − 1", [fair, price], unit="pct")
    s = calc(min(max((gap + span) / (2 * span) * 5, 0.0), 5.0), "valuation score",
             f"clamp((gap + {span}) ÷ {2 * span} × 5, 0, 5)", [g], unit="score")
    return ValuationCall(label, g, s)


@dataclass
class Decision:
    decision: str  # Buy | Watch | Pass | Blocked
    reason: str
    reasons: list[str] = field(default_factory=list)
    fragile: bool = False
    fragile_detail: str = ""
    low_confidence: bool = False


def decide(blocked: list[str], insufficient_history: bool, phase: int | None, business: Figure,
           call: ValuationCall, cfg: dict, min_business: float | None = None) -> Decision:
    dc = cfg["decision"]
    mn = min_business if min_business is not None else dc["min_business_buy"]
    low = dc["low_business"]
    b = business.value
    under, over = call.label == "Undervalued", call.label == "Overvalued"
    reasons = [f"Business score {b:.2f} (Buy needs ≥ {mn})" if b is not None else
               f"Business score not available ({business.reason})",
               f"Valuation call: {call.label}" + (f" (gap {call.gap.value:+.0%})" if call.gap.ok else "")]
    if blocked:
        return Decision("Blocked", "No decision: the data gate blocked this analysis.", blocked + reasons)
    if phase == 5 and b is not None and b >= mn and under:
        d = Decision("Watch", "Cheap, sound balance sheet, but shrinking.", reasons)
    elif phase == 5:
        d = Decision("Pass", "A declining business without the quality and discount needed.", reasons)
    elif b is None:
        d = Decision("Watch", "Not enough data to score the business yet.", reasons)
    elif b >= mn and under:
        d = Decision("Buy", "Good business at a price below fair value by more than the margin of safety.", reasons)
    elif b < low and under:
        d = Decision("Pass", "Possible value trap: cheap, but the business scores poorly.", reasons)
    elif b < low:
        d = Decision("Pass", "The business scores poorly on the checks that matter for its phase.", reasons)
    elif over and b >= mn:
        d = Decision("Watch", "Good business, wait for price.", reasons)
    elif over:
        d = Decision("Pass", "An average business at a price above fair value.", reasons)
    else:
        d = Decision("Watch", "Worth tracking for a better price or improving quality.", reasons)
    if insufficient_history and d.decision == "Buy":
        d = Decision("Watch", "Insufficient history: Watch at most. " + d.reason, reasons)
    elif insufficient_history:
        d.reasons.append("Insufficient history: the decision is capped at Watch.")
    return d


def fragile_check(methods: dict[str, MethodResult], weights: MethodWeights, price: Figure, mos: float,
                  base_label: str, ccy: str, cfg: dict) -> tuple[bool, str]:
    """Fragile if the valuation call flips anywhere in the DCF sensitivity grid (when DCF carries weight)."""
    if weights.weight("dcf") <= 0 or not methods["dcf"].has_value:
        return False, "DCF carries no weight"
    grid = methods["dcf"].details.get("grid") or {}
    flips = []
    for r, row in grid.items():
        for tg, v in row.items():
            if v != v:  # NaN cell (r ≤ tg)
                continue
            fv = blend_fair_value(methods, weights, ccy, replace={"dcf": max(v, 0.0)})
            lbl = valuation_call(fv, price, mos, cfg).label
            if lbl != base_label:
                flips.append(f"discount {r:.1%}, terminal {tg:.1%} → {lbl}")
    if flips:
        return True, f"The call flips in {len(flips)} grid cells, e.g. {flips[0]}."
    return False, "The call holds across the sensitivity grid."
