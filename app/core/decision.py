"""Margin of safety, valuation call and decision (SPEC §6.10)."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.core.metrics import Metrics
from app.core.overrides import Overrides
from app.core.scoring import MOAT, AreaScore
from app.core.sector import is_cyclical
from app.data.company import Company
from app.data.registry import Market

EPS = 1e-9


@dataclass
class MosResult:
    required: float
    steps: list[tuple[str, float]]
    clamped: bool = False
    overridden: bool = False
    pending: list[str] = field(default_factory=list)


@dataclass
class Decision:
    label: str                      # Buy, Watch, Pass, Blocked
    reason: str
    detail: list[str] = field(default_factory=list)


def required_mos(c: Company, m: Metrics, phase: int | None, market: Market, areas: dict[str, AreaScore],
                 ov: Overrides, cfg: dict) -> MosResult:
    r = cfg["mos"]
    pending = ["Report red flags (Phase 3)", "Hype check (Phase 3)"]
    steps = [("Starting point", r["base"])]
    if phase in (1, 2):
        steps.append(("Early lifecycle phase", r["early_phase"]))
    if is_cyclical(c.sector, c.industry, cfg):
        steps.append((f"Cyclical industry ({c.industry or c.sector})", r["cyclical"]))
    if market.emerging:
        steps.append((f"Emerging market listing ({market.name})", r["emerging_market"]))
    nd = m.v("net_debt_ebitda")
    if nd is not None and nd > r["high_debt_to_ebitda"]:
        steps.append((f"Net debt {nd:.1f}x EBITDA", r["high_debt"]))
    elif not m.is_bank and (m.v("net_debt") or 0) > 0 and m["ebitda"].ok and m.v("ebitda") <= 0:
        steps.append(("Net debt with no EBITDA to service it", r["high_debt"]))
    years, gone = int(m.v("history_years") or 0), m.missing_inputs
    if years < r["thin_data_years"] or len(gone) > r["thin_data_missing"]:
        why = f"{years} years of history" if years < r["thin_data_years"] else f"{len(gone)} key inputs not available"
        steps.append((f"Thin data: {why}", r["thin_data"]))
    moat, sd = areas[MOAT].final, m.v("op_margin_stdev")
    incomes = [f.value for f in m.series["net_income"].values()]
    if (moat is not None and moat >= r["wide_moat_score"] and incomes and min(incomes) >= 0
            and sd is not None and sd < r["stable_margin_stdev"]):
        steps.append(("Wide moat and stable earnings", r["wide_moat"]))
    raw = sum(x for _, x in steps)
    required = min(max(raw, r["min"]), r["max"])
    if ov.mos is not None:
        return MosResult(ov.mos, steps, False, True, pending)
    return MosResult(required, steps, abs(required - raw) > EPS, False, pending)


def valuation_call(gap: float | None, mos: float) -> str:
    if gap is None:
        return "Not available"
    if gap >= mos - EPS:
        return "Undervalued"
    if gap <= -mos + EPS:
        return "Overvalued"
    return "Fairly valued"


def valuation_score(gap: float | None, cfg: dict) -> float | None:
    if gap is None:
        return None
    lo, hi = cfg["decision"]["score_low"], cfg["decision"]["score_high"]
    return min(max((gap - lo) / (hi - lo) * 5, 0.0), 5.0)


def decide(*, blocked: list[str], phase: int | None, business: float | None, call: str,
           min_business: float, cfg: dict) -> Decision:
    """The decision table, evaluated in order."""
    d = cfg["decision"]
    if blocked:
        return Decision("Blocked", "No decision, because critical data failed its checks.", list(blocked))
    result = _table(phase, business, call, min_business, d["min_business"], d["trap_business"])
    if phase is None and result.label == "Buy":
        return Decision("Watch", "There is not enough history for a Buy, whatever the scores say.")
    return result


def _table(phase, business, call, min_business, sound, trap) -> Decision:
    at_least = lambda limit: business is not None and business >= limit - EPS
    under, over = call == "Undervalued", call == "Overvalued"
    if phase == 5:
        if at_least(sound) and under:
            return Decision("Watch", "Cheap with a sound balance sheet, but the business is shrinking.")
        return Decision("Pass", "A shrinking business without both a sound score and a clear margin of safety.")
    if business is None:
        return Decision("Watch", "There is not enough data to judge the business yet.")
    if at_least(min_business) and under:
        return Decision("Buy", "A good business at a price below fair value.")
    if not at_least(trap):
        return Decision("Pass", "Cheap, but the business scores poorly: a possible value trap." if under
                        else "The business scores poorly on the checks that matter for its phase.")
    if over:
        if at_least(min_business):
            return Decision("Watch", "A good business, but the price is ahead of fair value. Wait for a better price.")
        return Decision("Pass", "An average business at a price above fair value.")
    if under:
        return Decision("Watch", "Cheap, but the business is only average. Look into the weak checks first.")
    if call == "Not available":
        return Decision("Watch", "No fair value could be calculated, so there is no basis for a Buy.")
    return Decision("Watch", "Fairly priced. Worth tracking for a better price or improving quality.")
