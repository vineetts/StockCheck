"""Quality checks (SPEC §6.7), numbers-based area ratings and business score (§6.8)."""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import mean

from app.core.metrics import Metrics
from app.core.sector import SectorInfo
from app.core.weights import AreaWeights
from app.data.company import CompanyData
from app.data.provenance import Figure, calc, na, user

AREAS = ("Moat", "Management", "Growth & profits", "Balance sheet")


@dataclass
class Check:
    key: str
    area: str
    name: str
    status: str  # pass | warn | fail | na
    value_text: str
    thresholds: str
    why: str
    figures: list[Figure] = field(default_factory=list)
    reason: str = ""  # for n.a.


def grade(x: float | None, good: float, ok: float, higher: bool = True) -> str:
    if x is None:
        return "na"
    if higher:
        return "pass" if x >= good else "warn" if x >= ok else "fail"
    return "pass" if x <= good else "warn" if x <= ok else "fail"


def _p(x, d=1, signed=False):
    if x is None:
        return "not available"
    return f"{x * 100:+.{d}f}%" if signed else f"{x * 100:.{d}f}%"


def _pts(x):
    return "not available" if x is None else f"{x * 100:+.1f} pts a year"


def run_checks(m: Metrics, phase: int | None, sector: SectorInfo, discount: float | None, cfg: dict) -> list[Check]:
    c = cfg["checks"]
    out: list[Check] = []

    def add(key, area, name, f: Figure | None, status, value_text, thresholds, why, figures=None):
        reason = ""
        if status == "na":
            reason = (f.reason if f is not None and f.reason else "data not available")
        out.append(Check(key, area, name, status, value_text, thresholds, why,
                         figures if figures is not None else ([f] if f is not None else []), reason))

    g12 = phase in (1, 2)
    g_fig = m["rev_cagr"] if m["rev_cagr"].ok else m["rev_growth_latest"]
    g = g_fig.value

    # Moat
    f = m["gross_margin_trend"]
    t = c["gm_trend"]
    add("gm_trend", "Moat", "Gross-margin trend", f, grade(f.value, t["pass"], t["warn"]),
        (f"{_p(m.val('gross_margin_latest'))}, {_pts(f.value)}" if f.ok else "not available"),
        f"pass ≥ {t['pass'] * 100:+.1f} pts/yr, warn ≥ {t['warn'] * 100:+.1f}",
        "Stable or rising gross margin through cost inflation is the clearest sign of pricing power.",
        [f, m["gross_margin_latest"]])

    if phase is not None:
        # Management
        f = m["share_cagr"]
        good, ok = c["share_cagr"]["p12"] if g12 else c["share_cagr"]["p4"] if phase == 4 else c["share_cagr"]["p35"]
        add("share_cagr", "Management", "Share-count growth", f, grade(f.value, good, ok, higher=False),
            f"{_p(f.value, signed=True)} a year", f"pass ≤ {good:.1%}, warn ≤ {ok:.1%}",
            "A rising share count dilutes your stake. Growth companies get more leeway.")
        f = m["sbc_pct_rev"]
        good, ok = c["sbc_pct_rev"]["p12"] if g12 else c["sbc_pct_rev"]["p35"]
        add("sbc", "Management", "Stock-based pay vs revenue", f, grade(f.value, good, ok, higher=False),
            _p(f.value), f"pass ≤ {good:.0%}, warn ≤ {ok:.0%}",
            "It is a real cost that adjusted earnings hide, and it drives dilution.")
        if phase in (3, 4, 5):
            f = m["roic"]
            rc = c["roic_vs_wacc"]
            st = "na" if discount is None else grade(f.value, discount + rc["pass_spread"], discount + rc["warn_spread"])
            add("roic", "Management", "Return on invested capital vs WACC", f, st,
                f"{_p(f.value)} vs WACC {_p(discount)}",
                f"pass ≥ WACC + {rc['pass_spread'] * 100:.0f} pts, warn ≥ WACC",
                "Growth only creates value when returns beat the cost of capital.")
        if phase == 5:
            f = m["capital_return_ratio"]
            good, ok = c["cash_returned_p5"]
            add("cash_returned", "Management", "Returning cash, not defending", f, grade(f.value, good, ok),
                _p(f.value, 0), f"pass ≥ {good:.0%}, warn ≥ {ok:.0%}",
                "In decline, cash handed back usually beats cash spent defending a losing position.")

        # Growth & profits
        if phase in (1, 2):
            good, ok = c["rev_growth_p1"] if phase == 1 else c["rev_growth_p2"]
            add("rev_growth", "Growth & profits", "Revenue growth", g_fig, grade(g, good, ok),
                f"{_p(g)} a year", f"pass ≥ {good:.0%}, warn ≥ {ok:.0%}",
                "A startup has to prove demand; hyper growth should be well above the industry.")
        if phase == 2:
            f = m["op_margin_trend"]
            good, ok = c["losses_narrowing_p2"]
            add("losses_narrowing", "Growth & profits", "Losses narrowing", f, grade(f.value, good, ok),
                _pts(f.value), f"pass ≥ {good * 100:+.1f} pts/yr, warn ≥ {ok * 100:+.1f}",
                "Shrinking losses as a share of revenue show the model works.")
        if phase in (2, 3) and sector.software:
            f = m["rule_of_40"]
            good, ok = c["rule_of_40"]
            add("rule_of_40", "Growth & profits", "Rule of 40", f, grade(f.value, good, ok),
                "not available" if not f.ok else f"{f.value:.0f}", f"pass ≥ {good:.0f}, warn ≥ {ok:.0f}",
                "Software growth plus free-cash-flow margin should together reach 40.")
        if phase == 3:
            oc, rc_ = m["op_income_cagr"], m["rev_cagr"]
            st = ("na" if not (oc.ok and rc_.ok) else "pass" if oc.value > rc_.value else
                  "warn" if oc.value > 0 else "fail")
            add("op_leverage", "Growth & profits", "Operating profit outgrowing revenue", oc, st,
                f"{_p(oc.value)} vs {_p(rc_.value)} a year",
                "pass if op-income CAGR > revenue CAGR, warn if > 0",
                "Operating leverage means each extra dollar of sales drops disproportionately to profit.",
                [oc, rc_])
            f = m["op_margin_trend"]
            good, ok = c["om_expanding_p3"]
            add("om_expanding", "Growth & profits", "Operating margin expanding", f, grade(f.value, good, ok),
                _pts(f.value), f"pass ≥ {good * 100:+.1f} pts/yr, warn ≥ {ok * 100:+.1f}",
                "Margins should widen as the company scales.")
            fc, fl = m["fcf_cagr"], m["fcf"]
            st = ("pass" if fc.ok and fc.value > 0 else "warn" if fl.ok and fl.value > 0 else
                  "fail" if fl.ok else "na")
            add("fcf_growing", "Growth & profits", "Free cash flow growing", fc, st,
                f"{_p(fc.value)} a year", "pass if FCF CAGR > 0, warn if latest FCF > 0",
                "Free cash flow should turn positive and then compound.", [fc, fl])
        if phase == 4:
            good, ok = c["rev_growth_p4"]
            add("rev_still_growing", "Growth & profits", "Revenue still growing", g_fig, grade(g, good, ok),
                f"{_p(g)} a year", f"pass ≥ {good:.0%}, warn ≥ {ok:.0%}",
                "Mature is fine; shrinking is the start of decline.")
            if m.flags.get("dividend_payer"):
                good, ok = c["div_cover_p4"]
                if sector.reit and m["ffo"].ok:
                    divs = m["dividends"]
                    f = calc(m.val("ffo") / abs(divs.value) if divs.ok and divs.value else None,
                             "dividend cover (FFO)", "FFO ÷ dividends", [m["ffo"], divs], unit="x",
                             estimate="FFO approximated as net income + D&A")
                    name = "Dividend covered by FFO"
                else:
                    f, name = m["div_cover"], "Dividend covered by free cash flow"
                add("div_cover", "Growth & profits", name, f, grade(f.value, good, ok),
                    "not available" if not f.ok else f"{f.value:.1f}x", f"pass ≥ {good}x, warn ≥ {ok}x",
                    "A dividend paid from borrowing or reserves is not safe.")
        if phase in (1, 2) and m.flags.get("burning_cash"):
            f = m["runway_years"]
            good, ok = c["runway"]
            add("runway", "Balance sheet", "Cash runway", f, grade(f.value, good, ok),
                "not available" if not f.ok else f"{f.value:.1f} years", f"pass ≥ {good} yrs, warn ≥ {ok} yrs",
                "Enough cash to reach the next milestone without a dilutive raise.")
        if phase == 5:
            f = m["current_ratio"]
            good, ok = c["current_ratio_p5"]
            st = "na" if sector.financial else grade(f.value, good, ok)
            add("current_ratio", "Balance sheet", "Current ratio", f, st,
                "not available" if not f.ok else f"{f.value:.2f}x", f"pass ≥ {good}, warn ≥ {ok}",
                "The balance sheet has to outlast the decline.")

    ni = m["net_income"]
    if ni.ok and ni.value > 0:
        f = m["cash_conversion"]
        good, ok = c["cash_backed"]
        add("cash_backed", "Growth & profits", "Profits backed by cash", f, grade(f.value, good, ok),
            "not available" if not f.ok else f"{f.value:.2f}x FCF ÷ net income", f"pass ≥ {good}, warn ≥ {ok}",
            "Earnings that do not turn into cash are a red flag for quality.")

    # Balance sheet, every phase
    good, ok = c["debt_load"]
    nd, nde = m["net_debt"], m["net_debt_ebitda"]
    if sector.financial:
        add("debt_load", "Balance sheet", "Debt load", nd, "na", "limited applicability for banks and insurers",
            "uses capital ratios (not available)", "Debt is a bank's raw material; capital ratios are needed.")
    elif not nd.ok:
        add("debt_load", "Balance sheet", "Debt load", nd, "na", "not available",
            f"net cash or ND/EBITDA ≤ {good}x pass, ≤ {ok}x warn", "Leverage leaves little room if earnings dip.")
    elif nd.value <= 0:
        add("debt_load", "Balance sheet", "Debt load", nd, "pass", "net cash",
            f"net cash or ND/EBITDA ≤ {good}x pass, ≤ {ok}x warn", "More cash than debt.")
    else:
        st = grade(nde.value, good, ok, higher=False) if nde.ok else "fail"
        add("debt_load", "Balance sheet", "Debt load", nde, st,
            f"{nde.value:.1f}x net debt ÷ EBITDA" if nde.ok else "net debt with EBITDA ≤ 0",
            f"net cash or ND/EBITDA ≤ {good}x pass, ≤ {ok}x warn; net debt with EBITDA ≤ 0 fails",
            "Under 2x is comfortable; above 3.5x leaves little room if earnings dip.", [nde, nd])
    if m.flags.get("has_interest"):
        f = m["interest_cover"]
        good, ok = c["interest_cover"]
        st = "na" if sector.financial else grade(f.value, good, ok)
        add("interest_cover", "Balance sheet", "Interest cover", f, st,
            "limited applicability for banks and insurers" if sector.financial else
            ("not available" if not f.ok else f"{f.value:.1f}x"), f"pass ≥ {good}x, warn ≥ {ok}x",
            "How many times operating profit covers the interest bill.")
    return out


def check_mean(checks: list[Check], area: str, cfg: dict) -> float | None:
    sc = cfg["checks"]["status_score"]
    s = [sc[c.status] for c in checks if c.area == area and c.status in sc]
    return mean(s) if s else None


# ---------------------------------------------------------------------- dividend safety
@dataclass
class DividendSafety:
    score: int
    available: int
    items: list[tuple[str, bool | None, str]]


def dividend_safety(m: Metrics, cfg: dict) -> DividendSafety | None:
    if not m.flags.get("dividend_payer"):
        return None
    dc = cfg["dividend_safety"]
    items: list[tuple[str, bool | None, str]] = []
    fcf, div = m["fcf"], m["dividends"]
    if fcf.ok and div.ok:
        if fcf.value > 0:
            payout = abs(div.value) / fcf.value
            items.append(("FCF payout ≤ 60%", payout <= dc["fcf_payout_max"], f"{payout:.0%}"))
        else:
            items.append(("FCF payout ≤ 60%", False, "FCF not positive"))
    else:
        items.append(("FCF payout ≤ 60%", None, "not available"))
    fcfs, divs = m.series["fcf"], m.series["dividends"]
    years = [p for p in divs if divs[p].ok and p in fcfs and fcfs[p].ok]
    if years:
        covered = all(fcfs[p].value >= abs(divs[p].value) for p in years)
        items.append(("FCF covered the dividend every year", covered, f"{len(years)} years checked"))
    else:
        items.append(("FCF covered the dividend every year", None, "not available"))
    nd, nde = m["net_debt"], m["net_debt_ebitda"]
    if nd.ok and nd.value <= 0:
        items.append(("ND/EBITDA ≤ 2.5×", True, "net cash"))
    elif nde.ok:
        items.append(("ND/EBITDA ≤ 2.5×", nde.value <= dc["nd_ebitda_max"], f"{nde.value:.1f}x"))
    else:
        items.append(("ND/EBITDA ≤ 2.5×", None if not nd.ok else False, "not available" if not nd.ok else "EBITDA ≤ 0"))
    if "any_loss_year" in m.flags:
        items.append(("No annual net loss", not m.flags["any_loss_year"], "in available years"))
    else:
        items.append(("No annual net loss", None, "not available"))
    dps = [f.value for f in m.series["dps"].values() if f.ok]  # newest first
    if len(dps) >= 2:
        tol = cfg["metrics"]["dividend_cut_tolerance"]
        cut = any(newer < older * (1 - tol) for newer, older in zip(dps, dps[1:]))
        items.append(("No dividend cut", not cut, f"dividend per share over {len(dps)} years"))
    else:
        items.append(("No dividend cut", None, "needs two years of dividend per share"))
    return DividendSafety(sum(1 for _, ok, _ in items if ok), sum(1 for _, ok, _ in items if ok is not None), items)


# ---------------------------------------------------------------------- area ratings
def step_score(x: float | None, table: list[tuple[float, float]]) -> float | None:
    if x is None:
        return None
    for threshold, score in table:
        if x >= threshold:
            return score
    return table[-1][1]


def interp_score(x: float | None, anchors: list[tuple[float, float]]) -> float | None:
    if x is None:
        return None
    if x <= anchors[0][0]:
        return anchors[0][1]
    if x >= anchors[-1][0]:
        return anchors[-1][1]
    for (x0, y0), (x1, y1) in zip(anchors, anchors[1:]):
        if x0 <= x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0) if x1 > x0 else y1
    return None  # pragma: no cover


@dataclass
class SubScore:
    name: str
    score: float | None
    detail: str


@dataclass
class AreaScore:
    area: str
    numbers: float | None
    ai: float | None
    suggested: float | None  # combined numbers + AI
    final: float | None  # override wins
    overridden: bool
    subs: list[SubScore] = field(default_factory=list)
    note: str = ""


def area_scores(co: CompanyData, m: Metrics, checks: list[Check], discount: float | None,
                peer_gm: Figure | None, cfg: dict, overrides: dict[str, float] | None = None,
                ai: dict[str, float] | None = None) -> dict[str, AreaScore]:
    ac = cfg["areas"]
    overrides = overrides or {}
    ai = ai or {}
    out: dict[str, AreaScore] = {}

    # Moat: numbers rating = mean of available sub-scores
    subs = []
    gm = m.val("gross_margin_latest")
    subs.append(SubScore("Gross margin level", step_score(gm, ac["gm_level"]), _p(gm)))
    gmt = next((c for c in checks if c.key == "gm_trend"), None)
    sc = cfg["checks"]["status_score"]
    subs.append(SubScore("Gross-margin trend check", sc[gmt.status] * 5 if gmt and gmt.status in sc else None,
                         gmt.status if gmt else "n.a."))
    roic = [f.value for f in m.series.get("roic", {}).values() if f.ok]
    if roic and discount is not None:
        spread = mean(roic) - discount
        subs.append(SubScore("ROIC − WACC (average of available years)", step_score(spread, ac["roic_spread"]),
                             f"{spread * 100:+.1f} pts over {len(roic)} years"))
    else:
        subs.append(SubScore("ROIC − WACC (average of available years)", None, "not available"))
    if peer_gm is not None and peer_gm.ok and gm is not None:
        diff = gm - peer_gm.value
        subs.append(SubScore("Gross margin vs peer median", interp_score(diff, ac["gm_vs_peer_anchors"]),
                             f"{diff * 100:+.1f} pts vs {_p(peer_gm.value)}"))
    else:
        subs.append(SubScore("Gross margin vs peer median", None, "no peers"))
    out["Moat"] = _combine("Moat", subs, ai.get("Moat"), overrides.get("Moat"), ac["ai_share"])

    # Management: mean of Management checks × 5 and insider sub-score
    subs = [SubScore(c.name, sc[c.status] * 5, c.status) for c in checks
            if c.area == "Management" and c.status in sc]
    ins = co.insider_pct.value if co.insider_pct.ok else None
    subs.append(SubScore("Insider ownership", step_score(ins, ac["insider"]), _p(ins)))
    out["Management"] = _combine("Management", subs, ai.get("Management"), overrides.get("Management"),
                                 ac["ai_share"])

    for area in ("Growth & profits", "Balance sheet"):
        mval = check_mean(checks, area, cfg)
        subs = [SubScore(c.name, sc[c.status] * 5, c.status) for c in checks if c.area == area and c.status in sc]
        score = mval * 5 if mval is not None else None
        ov = overrides.get(area)
        out[area] = AreaScore(area, score, None, score, ov if ov is not None else score, ov is not None, subs,
                              "" if score is not None else "no applicable checks")
    return out


def _combine(area, subs, ai_score, override, ai_share) -> AreaScore:
    avail = [s.score for s in subs if s.score is not None]
    numbers = mean(avail) if avail else None
    if numbers is not None and ai_score is not None:
        suggested = (1 - ai_share) * numbers + ai_share * ai_score
        note = f"{1 - ai_share:.0%} numbers + {ai_share:.0%} AI"
    elif numbers is not None:
        suggested, note = numbers, "100% numbers (AI rating not run)"
    else:
        suggested, note = ai_score, "AI only" if ai_score is not None else "no data"
    return AreaScore(area, numbers, ai_score, suggested, override if override is not None else suggested,
                     override is not None, subs, note)


@dataclass
class BusinessScore:
    value: Figure
    parts: list[tuple[str, float | None, float]]  # area, score, effective weight %


def business_score(areas: dict[str, AreaScore], weights: AreaWeights | None) -> BusinessScore:
    if weights is None:
        return BusinessScore(na("business score", "phase unknown: no area weights (set the phase to score)"), [])
    w = weights.final
    avail = {a: s.final for a, s in areas.items() if s.final is not None and w.get(a, 0) > 0}
    total_w = sum(w[a] for a in avail)
    parts = [(a, areas[a].final, (w[a] / total_w * 100) if a in avail and total_w else 0.0) for a in AREAS]
    if not total_w:
        return BusinessScore(na("business score", "no area could be scored"), parts)
    v = sum(avail[a] * w[a] for a in avail) / total_w
    note = None
    if len(avail) < len(AREAS):
        note = "weights renormalised over areas with a score: " + ", ".join(avail)
    inputs = [user(areas[a].final, f"{a} score") if areas[a].overridden else
              calc(areas[a].final, f"{a} score", areas[a].note) for a in avail]
    return BusinessScore(calc(v, "business score", "Σ area score × area weight", inputs, unit="score",
                              note=note), parts)
