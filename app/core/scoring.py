"""Quality checks, dividend safety and area scores (SPEC §6.7, §6.8)."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.core.metrics import Metrics, series_average
from app.core.overrides import Overrides
from app.core.weights import AREAS
from app.data.company import Company
from app.data.provenance import Figure, calc, missing

POINTS = {"pass": 1.0, "warn": 0.5, "fail": 0.0}
MOAT, MANAGEMENT, GROWTH, BALANCE = AREAS


@dataclass
class Check:
    area: str
    name: str
    status: str                 # pass, warn, fail, na
    text: str
    why: str
    threshold: str
    figure: Figure


@dataclass
class SubScore:
    name: str
    score: float | None
    text: str


@dataclass
class AreaScore:
    area: str
    suggested: float | None
    final: float | None
    parts: list[SubScore] = field(default_factory=list)
    overridden: bool = False
    reason: str = ""


@dataclass
class DividendSafety:
    score: int | None
    assessed: int
    tests: list[tuple[str, bool | None, str]]
    reason: str = ""


def grade(x: float | None, thresholds, higher=True) -> str:
    good, ok = thresholds
    if x is None:
        return "na"
    x, good, ok = (x, good, ok) if higher else (-x, -good, -ok)
    return "pass" if x >= good - 1e-12 else "warn" if x >= ok - 1e-12 else "fail"


def run_checks(m: Metrics, phase: int | None, wacc: float, cfg: dict) -> list[Check]:
    t = cfg["checks"]
    out: list[Check] = []

    def add(area, name, fig: Figure, fmt, thresholds, why, *, higher=True, status=None, rule="", show=None):
        good, ok = thresholds or (None, None)
        sign = ("≥", "≥") if higher else ("≤", "≤")
        out.append(Check(area, name, status or grade(fig.value, thresholds, higher),
                         show or (fmt(fig.value) if fig.ok else f"not available ({fig.reason})"), why,
                         rule or f"pass {sign[0]} {fmt(good)}, warning {sign[1]} {fmt(ok)}", fig))

    pct = lambda x: f"{x:.1%}"
    pts = lambda x: f"{x * 100:+.1f} pts a year"
    times = lambda x: f"{x:.1f}x"
    early = phase in (1, 2)

    add(MOAT, "Gross margin holding up", m["gross_margin_trend"], pts, t["gm_trend"],
        "Stable or rising gross margin through cost inflation is the clearest sign of pricing power.")

    if phase:
        sc = t["share_growth_early"] if early else t["share_growth_mature"] if phase == 4 else t["share_growth_mid"]
        add(MANAGEMENT, "Share count growth", m["share_cagr"], pct, sc,
            "A rising share count dilutes your stake. Growth companies get more leeway.", higher=False)
        add(MANAGEMENT, "Stock-based pay vs revenue", m["sbc_revenue"], pct, t["sbc_early"] if early else t["sbc_late"],
            "It is a real cost that adjusted earnings hide, and it drives dilution.", higher=False)
        if not early:
            add(MANAGEMENT, "Return on capital vs discount rate", m["roic"], pct,
                [wacc + s for s in t["roic_spread"]], "Growth only creates value when returns beat the cost of capital.")
    if phase == 5:
        add(MANAGEMENT, "Returning cash, not defending", m["capital_return_ratio"], pct, t["decline_payout"],
            "In decline, cash handed back usually beats cash spent defending a losing position.")

    if phase == 1:
        add(GROWTH, "Revenue growth", m["growth"], pct, t["growth_startup"], "A startup has to prove people want the product.")
    if phase == 2:
        add(GROWTH, "Revenue growth", m["growth"], pct, t["growth_hyper"], "Hyper growth should be well above the industry.")
        add(GROWTH, "Losses narrowing", m["op_margin_trend"], pts, t["losses_narrowing"],
            "Shrinking losses as a share of revenue show the model works.")
    if phase in (2, 3) and m.is_software:
        add(GROWTH, "Rule of 40", m["rule_of_40"], pct, t["rule_of_40"],
            "Growth plus cash margin shows whether a software company is balancing the two.")
    if phase == 3:
        oc, rc = m["op_income_cagr"], m["revenue_cagr"]
        add(GROWTH, "Operating profit outgrowing revenue", oc, pct, None,
            "Operating leverage means each extra dollar of sales drops disproportionately to profit.",
            status="na" if not (oc.ok and rc.ok) else "pass" if oc.value > rc.value else "warn" if oc.value > 0 else "fail",
            rule="pass if faster than revenue, warning if above zero",
            show=f"{pct(oc.value)} vs revenue {pct(rc.value)}" if oc.ok and rc.ok else None)
        add(GROWTH, "Operating margin expanding", m["op_margin_trend"], pts, t["margin_expanding"],
            "Margins should widen as the company scales.")
        fc, f = m["fcf_cagr"], m["fcf"]
        add(GROWTH, "Free cash flow growing", fc, pct, None, "Free cash flow should turn positive and then compound.",
            status="pass" if fc.ok and fc.value > 0 else "na" if not f.ok else "warn" if f.value > 0 else "fail",
            rule="pass if growing, warning if the latest year is positive",
            show=None if fc.ok or not f.ok else f"growth rate not available, latest year {'positive' if f.value > 0 else 'negative'}")
    if phase == 4:
        add(GROWTH, "Revenue still growing", m["growth"], pct, t["growth_mature"], "Mature is fine; shrinking is the start of decline.")
        if m["dividends"].ok and m["dividends"].value > 0:
            add(GROWTH, "Dividend covered by " + ("FFO" if m.is_reit else "free cash flow"), m["dividend_cover"], times,
                t["dividend_cover"], "A dividend paid from borrowing or reserves is not safe.")
    if m["net_income"].ok and m["net_income"].value > 0:
        add(GROWTH, "Profits backed by cash", m["cash_conversion"], times, t["cash_conversion"],
            "Earnings that do not turn into cash are a red flag for quality.")

    if early and m["fcf"].ok and m["fcf"].value < 0:
        add(BALANCE, "Cash runway", m["runway"], lambda x: f"{x:.1f} years", t["runway_years"],
            "Enough cash to reach the next milestone without a dilutive raise.")
    nd, eb = m["net_debt"], m["ebitda"]
    debt_kw = {}
    if not m.is_bank:
        if nd.ok and nd.value <= 0:
            debt_kw = dict(status="pass", show="net cash")
        elif nd.ok and eb.ok and eb.value <= 0:
            debt_kw = dict(status="fail", show="net debt with no EBITDA to service it")
    add(BALANCE, "Debt load (net debt / EBITDA)", nd if debt_kw else m["net_debt_ebitda"], times, t["debt_to_ebitda"],
        "Under 2x is comfortable; above 3.5x leaves little room if earnings dip.", higher=False, **debt_kw)
    if m["interest_expense"].ok and m["interest_expense"].value:
        add(BALANCE, "Interest cover", m["interest_cover"], times, t["interest_cover"],
            "How many times operating profit covers the interest bill.")
    if phase == 5:
        add(BALANCE, "Short-term liquidity (current ratio)", m["current_ratio"], lambda x: f"{x:.2f}x", t["current_ratio"],
            "The balance sheet has to outlast the decline.")
    return out


def dividend_safety(m: Metrics, cfg: dict) -> DividendSafety:
    d = cfg["dividend_safety"]
    if not m["dividends"].ok or m["dividends"].value <= 0:
        return DividendSafety(None, 0, [], "no dividend paid" if m["dividends"].ok else m["dividends"].reason)
    cash = m.series["ffo"] if m.is_reit else m.series["fcf"]
    name = "FFO" if m.is_reit else "free cash flow"
    divs = m.series["dividends"]
    both = {} if m.is_bank else {p: (cash[p].value, abs(divs[p].value)) for p in cash if p in divs}
    latest = both.get(m.period)
    payout = latest[1] / latest[0] if latest and latest[0] > 0 else None
    ratio, nd = m.v("net_debt_ebitda"), m.v("net_debt")
    debt_ok = None if m.is_bank or nd is None else True if nd <= 0 else ratio <= d["max_debt_to_ebitda"] if ratio is not None else (
        False if m["ebitda"].ok else None)
    incomes = [f.value for f in m.series["net_income"].values()]
    dps = [f.value for f in m.series["dps"].values()]        # newest first
    cuts = [new < old * (1 - d["cut_tolerance"]) for new, old in zip(dps, dps[1:])]
    tests = [
        (f"Payout at most {d['max_payout']:.0%} of {name}", None if latest is None else payout is not None and payout <= d["max_payout"],
         f"{payout:.0%}" if payout is not None else f"{name} not positive" if latest else "not available"),
        (f"Covered by {name} every year", all(a >= b for a, b in both.values()) if both else None, f"{len(both)} years checked"),
        (f"Net debt / EBITDA at most {d['max_debt_to_ebitda']}x", debt_ok,
         "net cash" if nd is not None and nd <= 0 and not m.is_bank else f"{ratio:.1f}x" if ratio is not None else "not available"),
        ("No annual loss", all(i >= 0 for i in incomes) if incomes else None, f"{len(incomes)} years checked"),
        ("No dividend cut", not any(cuts) if cuts else None, f"{len(dps)} years checked"),
    ]
    assessed = sum(r is not None for _, r, _ in tests)
    if assessed < d["min_assessed"]:
        return DividendSafety(None, assessed, tests, f"only {assessed} of 5 tests could be assessed")
    return DividendSafety(sum(bool(r) for _, r, _ in tests), assessed, tests)


# ---------------------------------------------------------------- area scores
def interpolate(points, x: float) -> float:
    """Straight line between (x, score) points, flat outside them."""
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def banded(bands, floor: float, x: float) -> float:
    return next((score for limit, score in bands if x >= limit), floor)


def _mean(parts: list[SubScore]) -> float | None:
    scores = [p.score for p in parts if p.score is not None]
    return sum(scores) / len(scores) if scores else None


def _check_parts(checks: list[Check], area: str) -> list[SubScore]:
    return [SubScore(c.name, POINTS[c.status] * 5 if c.status in POINTS else None, f"{c.status if c.status != 'na' else 'not available'}: {c.text}")
            for c in checks if c.area == area]


def peer_margin(peers: list) -> Figure:
    from statistics import median
    known = {p.symbol: p.gross_margin for p in peers if p.gross_margin.ok}
    return (calc(median(f.value for f in known.values()), f"median gross margin of {len(known)} peers", known)
            if known else missing("no peers with a gross margin"))


def moat_parts(m: Metrics, checks: list[Check], peers: list, wacc: float, cfg: dict) -> list[SubScore]:
    r = cfg["ratings"]
    gm = m.v("gross_margin")
    parts = [SubScore("Gross margin level", None if gm is None else banded(r["gross_margin"], r["gross_margin_floor"], gm),
                      "not available" if gm is None else f"{gm:.1%}")]
    parts += _check_parts(checks, MOAT)
    avg = series_average(m.series["roic"], "return on invested capital")
    if avg.ok:
        spread = avg.value - wacc
        score = r["roic_spread_below"] if spread < 0 else interpolate(r["roic_spread"], spread)
        parts.append(SubScore("Return on capital above discount rate", score,
                              f"{spread * 100:+.1f} pts, {len(m.series['roic'])}-year average"))
    else:
        parts.append(SubScore("Return on capital above discount rate", None, "not available"))
    peer = peer_margin(peers)
    if gm is not None and peer.ok:
        gap = gm - peer.value
        parts.append(SubScore("Gross margin vs peers", interpolate(r["peer_margin"], gap), f"{gap * 100:+.1f} pts vs peer median"))
    else:
        parts.append(SubScore("Gross margin vs peers", None, "add peers" if gm is not None else "not available"))
    return parts


def management_parts(c: Company, checks: list[Check], cfg: dict) -> list[SubScore]:
    r = cfg["ratings"]
    own = c.fact("insider_pct").value
    return _check_parts(checks, MANAGEMENT) + [
        SubScore("Insider ownership", None if own is None else banded(r["insider"], r["insider_floor"], own),
                 "not available" if own is None else f"{own:.1%}")]


def area_scores(c: Company, m: Metrics, checks: list[Check], peers: list, wacc: float, ov: Overrides,
                cfg: dict) -> dict[str, AreaScore]:
    parts = {MOAT: moat_parts(m, checks, peers, wacc, cfg), MANAGEMENT: management_parts(c, checks, cfg),
             GROWTH: _check_parts(checks, GROWTH), BALANCE: _check_parts(checks, BALANCE)}
    out = {}
    for area, ps in parts.items():
        suggested = _mean(ps)
        chosen = ov.area_scores.get(area)
        out[area] = AreaScore(area, suggested, suggested if chosen is None else chosen, ps, chosen is not None,
                              "" if suggested is not None else "no check in this area could be run")
    return out


def business_score(areas: dict[str, AreaScore], weights: dict[str, float]) -> float | None:
    """Weighted average of area scores; an area with no score drops out and the rest renormalise."""
    usable = [(a.final, weights[k]) for k, a in areas.items() if a.final is not None and weights[k] > 0]
    total = sum(w for _, w in usable)
    return sum(s * w for s, w in usable) / total if total else None
