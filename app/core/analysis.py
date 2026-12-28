"""The single-stock pipeline (SPEC §3.4), numbers only. Pure: no network, no storage."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.config import config
from app.core import decision as D
from app.core import metrics as M
from app.core import phase as P
from app.core import scoring as S
from app.core import wacc as W
from app.core import weights as WT
from app.core.methods import catalogue as C
from app.core.overrides import Overrides
from app.data.company import PRICE_SOURCE, Company
from app.data.provenance import Figure, calc
from app.data.registry import market_of
from app.qa import data_gate


@dataclass
class Analysis:
    company: Company
    peers: list
    overrides: Overrides
    metrics: M.Metrics
    phase: P.PhaseResult
    rates: dict[str, Figure]
    ratings: dict[str, float]
    weights: dict[str, float]
    custom_weights: bool
    default_area_weights: dict[str, float]
    area_weights: dict[str, float]
    valuation: C.Valuation
    checks: list[S.Check]
    dividend: S.DividendSafety
    areas: dict[str, S.AreaScore]
    business: Figure
    fair: Figure
    gap: Figure
    mos: D.MosResult
    call: str
    valuation_score: float | None
    decision: D.Decision
    min_business: float
    fragile: bool | None            # None when the DCF carries no weight
    gate: list[data_gate.GateItem]
    confidence: str
    notes: list[str]


def analyse(c: Company, peers: list | None = None, overrides: Overrides | None = None,
            cfg: dict | None = None, today: date | None = None) -> Analysis:
    cfg, ov, peers, today = cfg or config(), overrides or Overrides(), peers or [], today or date.today()
    market = market_of(c.symbol, cfg)
    gate = data_gate.run(c, cfg, today)
    m = M.compute(c, cfg, ov.maintenance_capex)
    ph = P.detect(m, cfg, ov.phase)
    phase = ph.phase
    rates = W.discount_rate(c, m, market, ov, cfg)
    wacc = rates["wacc"].value

    default_areas, area_w = WT.area_weights(phase, ov, cfg)         # before any score exists
    ratings = WT.method_ratings(phase, m, cfg)
    custom = bool(ov.method_weights and sum(ov.method_weights.values()) > 0)

    val = C.value_all(c, m, peers, rates, market, ov, cfg)
    weights = WT.method_weights({**{k: 0 for k in ratings}, **ov.method_weights} if custom else ratings, val.values)
    checks = S.run_checks(m, phase, wacc, cfg)
    areas = S.area_scores(c, m, checks, peers, wacc, ov, cfg)
    score = S.business_score(areas, area_w)
    business = calc(score, "sum of area score x area weight",
                    {a: Figure(x.final, source="your override" if x.overridden else "calculated", reason=x.reason)
                     for a, x in areas.items()}, reason="no area could be scored" if score is None else "")

    gone = m.missing_inputs
    gate.append(data_gate.GateItem("Completeness", "warn" if len(gone) > cfg["mos"]["thin_data_missing"] else "pass",
                                   f"not available: {', '.join(gone)}" if gone else "all key inputs are available"))
    unscored = [x.area for x in areas.values() if x.final is None]
    if unscored:
        gate.append(data_gate.GateItem("Area scores", "warn", f"could not be scored: {', '.join(unscored)}"))

    plain = {k: f.value for k, f in val.values.items()}
    price = c.fact("price")
    used = {C.NAMES[k]: val.values[k] for k, w in weights.items() if w > 0}
    fair = calc(WT.blend(weights, plain), "weighted blend of " + (", ".join(
        f"{C.NAMES[k]} {w:.0%}" for k, w in weights.items() if w > 0) or "no methods"), used,
        reason="" if used else "no method that suits this phase produced a value")
    gap = calc(fair.value / price.value - 1 if fair.ok and price.ok and price.value > 0 else None, "fair value / price - 1",
               {"fair value": fair, "price": price})
    mos = D.required_mos(c, m, phase, market, areas, ov, cfg)
    call = D.valuation_call(gap.value, mos.required)
    min_business = ov.min_business if ov.min_business is not None else cfg["decision"]["min_business"]
    # An overridden phase cannot make up for history that is not there.
    short = (m.v("history_years") or 0) < cfg["phase"]["min_years"]
    dec = D.decide(blocked=data_gate.blocked(gate), phase=phase, business=business.value, call=call,
                   min_business=min_business, cfg=cfg)
    if short and dec.label == "Buy":
        dec = D.Decision("Watch", "There is not enough history for a Buy, whatever the scores say.")

    conflict = m.op_income_conflict
    if conflict:
        gate.append(data_gate.GateItem("Operating income", "warn", conflict + (" EBIT is used instead." if m.ebit_used else "")))
    if conflict and not m.ebit_used:
        if ph.confidence == "normal":
            ph.confidence = "low"
        if dec.label == "Buy":
            dec = D.Decision("Watch", "The source's profit figures contradict each other, so this cannot be a Buy until you check them.")
    if dec.label == "Buy" and any(x.name == PRICE_SOURCE and x.status == "stale" for x in c.sources):
        dec = D.Decision("Watch", "The price could not be refreshed, so this cannot be a Buy until it is.")

    fragile = None
    if weights.get("dcf") and gap.ok:
        fragile = any(D.valuation_call(WT.blend(weights, {**plain, "dcf": cell}) / price.value - 1, mos.required) != call
                      for row in val.grid for _, _, cell in row if cell is not None)

    a = Analysis(c, peers, ov, m, ph, rates, ratings, weights, custom, default_areas, area_w, val, checks,
                 S.dividend_safety(m, cfg), areas, business, fair, gap, mos, call, D.valuation_score(gap.value, cfg),
                 dec, min_business, fragile, gate, data_gate.confidence(gate), [])
    if dec.label != "Blocked":
        dec.detail = _reasons(a)
    a.notes = _notes(a, cfg)
    return a


def _reasons(a: Analysis) -> list[str]:
    out = []
    if a.business.ok:
        ranked = sorted((x for x in a.areas.values() if x.final is not None), key=lambda x: x.final)
        text = f"Business score {a.business.value:.2f} of 5, against {a.min_business:.2f} needed for a Buy"
        if len(ranked) > 1:
            text += f". Strongest: {ranked[-1].area} ({ranked[-1].final:.1f}). Weakest: {ranked[0].area} ({ranked[0].final:.1f})"
        out.append(text + ".")
    if a.gap.ok:
        where = "above" if a.gap.value >= 0 else "below"
        out.append(f"Fair value is {abs(a.gap.value):.0%} {where} the price. The margin needed is {a.mos.required:.0%}, "
                   f"so it is {a.call.lower()}.")
    else:
        out.append(f"Fair value is not available: {a.fair.reason or a.gap.reason}.")
    ex = a.valuation.excess_return
    if ex.ok:
        out.append(f"The price implies a return of {a.valuation.expected_return.value:.1%} a year, "
                   f"{abs(ex.value) * 100:.1f} points {'above' if ex.value >= 0 else 'below'} the discount rate.")
    fails = [c.name for c in a.checks if c.status == "fail"]
    if fails:
        out.append("Failing checks: " + ", ".join(fails) + ".")
    return out


def _notes(a: Analysis, cfg: dict) -> list[str]:
    c, m, out = a.company, a.metrics, []
    if c.quote_type and c.quote_type != "EQUITY":
        return out                  # a fund or index: none of this applies
    if m.ebit_used:
        out.append(f"{m.op_income_conflict} EBIT is used instead, in every year. It can include one-off items, so compare it "
                   "with the annual report.")
    elif m.op_income_conflict:
        out.append(f"{m.op_income_conflict} The phase, margins and checks may be wrong. Compare with the annual report and "
                   "set the phase yourself if needed.")
    if not c.industry:
        out.append("The source gave no industry, so the rules for banks, REITs, software and cyclical companies were not "
                   "applied. If this is one of those, the result may be wrong.")
    if gaps := data_gate.missing_years(c):
        out.append(f"There is {gaps}, so growth across the gap is a yearly average.")
    if c.fact("shares").ok and c.fact("shares").estimate:
        out.append(f"Share count: {c.fact('shares').estimate}. Every per-share value depends on it.")
    bad = [p.symbol for p in a.peers if p.error]
    if bad:
        out.append(f"No data for peer {', '.join(bad)}, so it is not counted. Check the ticker.")
    if a.ratings.get("dcf") and not a.valuation.values["dcf"].ok and not m.is_bank:
        out.append(f"The DCF is left out of fair value: {a.valuation.dcf_reason}. The other methods make up the difference.")
    if m.is_bank:
        out.append("Banks and insurers do not fit margin, cash-flow or debt checks, so this analysis has limited "
                   "applicability. Capital ratios are not available from the data source.")
    elif m.is_reit:
        out.append("For a REIT, book value stands in for net asset value, and dividend cover uses funds from operations "
                   "derived from the statements.")
    elif c.sector == "Financial Services":
        out.append("Financial companies can fit margin and cash-flow checks poorly. Treat the scores with care.")
    if m.is_commodity:
        out.append("Cyclical: earnings and cash-flow methods use the average of the available years, not the latest year.")
    if a.phase.confidence == "low":
        out.append("This company sits near a phase boundary. Confirm the phase, or set it yourself.")
    if a.phase.phase is None:
        out.append(f"{a.phase.reason} The analysis is limited and can never be a Buy.")
    generic = [C.MULTIPLE_NAMES[k] for k, f in a.valuation.multiples.items() if f.source == "config default"]
    if generic and not a.custom_weights:
        strong = " Sales multiples vary hugely by industry, so fair value means little here without peers." if a.phase.phase in (1, 2) else ""
        out.append(f"Generic fair multiples are in use ({', '.join(generic)}). Add peers for better ones.{strong}")
    d = a.valuation.dcf_detail
    if d and a.weights.get("dcf") and d["terminal_share"] > cfg["valuation"]["terminal_share_warning"]:
        out.append(f"{d['terminal_share']:.0%} of the DCF value comes from after the forecast, so it leans on long-run assumptions.")
    if a.fragile:
        out.append("Fragile: small changes to the discount rate or terminal growth change the valuation call.")
    price, high = c.fact("price"), c.fact("high52")
    if price.ok and high.ok and high.value > 0 and price.value <= high.value * (1 - cfg["mos"]["far_below_high"]):
        out.append(f"The price is {1 - price.value / high.value:.0%} below its 52-week high. Check whether the fall reflects "
                   "real deterioration. It does not lower the margin of safety.")
    scored = sum(x.final is not None for x in a.areas.values())
    if scored < 4:
        out.append(f"Only {scored} of 4 business areas could be scored; the others are left out and the weights adjusted.")
    return out
