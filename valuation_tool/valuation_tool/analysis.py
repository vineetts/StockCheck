"""Business analysis: financial metrics, lifecycle phase, and phase-aware quality checks.

The phase framework (startup, hyper growth, operating leverage, capital return,
decline) and the idea that the phase decides which metrics and valuation methods
apply are adapted from Brian Feroldi's Stock Simplifier. Thresholds are our own.
"""
from __future__ import annotations

import math
from statistics import pstdev

import valuation as V


# ---------------------------------------------------------------- helpers
def _ok(x):
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def latest(d: dict):
    return next(iter(d.values()), None) if d else None


def ratio(a: dict, b: dict) -> dict:
    """a/b for each year both have (newest first)."""
    return {y: a[y] / b[y] for y in a if y in b and _ok(a[y]) and _ok(b.get(y)) and b[y]}


def trend(d: dict) -> float | None:
    """Average change per year, newest minus oldest."""
    v = [x for x in d.values() if _ok(x)]
    return (v[0] - v[-1]) / (len(v) - 1) if len(v) >= 2 else None


def yoy(d: dict) -> float | None:
    v = [x for x in d.values() if _ok(x)]
    return v[0] / v[1] - 1 if len(v) >= 2 and v[1] > 0 else None


# ---------------------------------------------------------------- metrics
def compute_metrics(co: dict) -> dict:
    f = co["fin"]
    rev = f["revenue"]
    gm, om, fm = ratio(f["gross_profit"], rev), ratio(f["operating_income"], rev), ratio(f["fcf"], rev)

    tax_rate = 0.25
    pre, tax = latest(f["pretax_income"]), latest(f["tax_provision"])
    if _ok(pre) and _ok(tax) and pre > 0:
        tax_rate = min(max(tax / pre, 0.0), 0.40)

    op_inc = latest(f["operating_income"])
    debt, cash, equity = latest(f["debt"]) or 0, latest(f["cash"]) or 0, latest(f["equity"])
    invested = latest(f["invested_capital"])
    if not _ok(invested) and _ok(equity):
        invested = equity + debt - cash
    roic = op_inc * (1 - tax_rate) / invested if _ok(op_inc) and _ok(invested) and invested > 0 else None

    ebitda = latest(f["ebitda"])
    net_debt = debt - cash
    interest = latest(f["interest_expense"])
    ni, fcf, ocf = latest(f["net_income"]), latest(f["fcf"]), latest(f["ocf"])
    div, buy = abs(latest(f["dividends"]) or 0), abs(latest(f["buybacks"]) or 0)
    sbc, r0 = latest(f["sbc"]), latest(rev)
    ca, cl = latest(f["current_assets"]), latest(f["current_liabilities"])

    return {
        "revenue": rev, "gross_margin": gm, "op_margin": om, "fcf_margin": fm,
        "rev_years": len(rev),
        "rev_cagr": V.cagr(list(rev.values())),
        "rev_growth_latest": yoy(rev),
        "op_income_cagr": V.cagr(list(f["operating_income"].values())),
        "fcf_cagr": V.cagr(list(f["fcf"].values())),
        "gm_latest": latest(gm), "gm_trend": trend(gm),
        "gm_stdev": pstdev(gm.values()) if len(gm) >= 2 else None,
        "om_latest": latest(om), "om_trend": trend(om),
        "fcf_margin_latest": latest(fm),
        "tax_rate": tax_rate, "roic": roic,
        "net_debt": net_debt,
        "net_debt_ebitda": net_debt / ebitda if _ok(ebitda) and ebitda > 0 else None,
        "ebitda": ebitda,
        "interest_cover": op_inc / abs(interest) if _ok(op_inc) and _ok(interest) and interest else None,
        "has_interest": _ok(interest) and abs(interest) > 0,
        "share_cagr": V.cagr(list(f["shares"].values())),
        "sbc_pct_rev": sbc / r0 if _ok(sbc) and _ok(r0) and r0 > 0 else None,
        "cash_conversion": fcf / ni if _ok(fcf) and _ok(ni) and ni > 0 else None,
        "net_income": ni, "fcf": fcf, "ocf": ocf,
        "dividends": div, "buybacks": buy,
        "capital_return_ratio": (div + buy) / ocf if _ok(ocf) and ocf > 0 else None,
        "div_cover": fcf / div if div and _ok(fcf) else None,
        "current_ratio": ca / cl if _ok(ca) and _ok(cl) and cl > 0 else None,
        "runway_years": cash / -fcf if _ok(fcf) and fcf < 0 and cash > 0 else None,
    }


# ---------------------------------------------------------------- phases
PHASES = {
    1: {"name": "Startup", "value_from": "Product and market fit",
        "key_metric": "Revenue growth and cash runway",
        "judge_mgmt": "on execution: hitting milestones without heavy dilution",
        "weights": {"P/S": 60, "P/GP": 40},
        "value_note": "No reliable cash flows to discount, so only sales-based multiples carry information."},
    2: {"name": "Hyper Growth", "value_from": "Revenue growth",
        "key_metric": "Revenue growth with losses narrowing",
        "judge_mgmt": "on growth efficiency: how much revenue each dollar of losses buys",
        "weights": {"P/S": 50, "P/GP": 50},
        "value_note": "Earnings are negative by design, so price to sales and gross profit do the work. "
                      "A reverse DCF checks what the price assumes."},
    3: {"name": "Operating Leverage", "value_from": "Margin expansion",
        "key_metric": "Operating margin expanding",
        "judge_mgmt": "on scaling: costs growing slower than revenue",
        "weights": {"DCF": 30, "P/E": 20, "EV/EBITDA": 20, "P/S": 15, "P/GP": 15},
        "value_note": "Earnings-based methods start to work, but trailing figures understate a fast-rising base."},
    4: {"name": "Capital Return", "value_from": "Dividends, buybacks and acquisitions",
        "key_metric": "Free cash flow and return on invested capital",
        "judge_mgmt": "on capital allocation: buybacks, dividends and acquisitions that earn their cost",
        "weights": {"DCF": 40, "P/E": 25, "EV/EBITDA": 20, "Graham": 15},
        "value_note": "Cash flows are large and predictable, so DCF and earnings multiples are most reliable here."},
    5: {"name": "Decline", "value_from": "Asset value",
        "key_metric": "Balance sheet strength and asset value",
        "judge_mgmt": "on returning cash rather than defending a shrinking business",
        "weights": {"P/B": 60, "Graham": 40},
        "value_note": "Cash-flow methods extrapolate falling earnings, so asset-based value and a wide margin of safety take over."},
}


def detect_phase(m: dict) -> dict:
    """Three-signal test: is revenue growing, is it profitable, is it returning capital?"""
    g = m["rev_cagr"] if _ok(m["rev_cagr"]) else m["rev_growth_latest"]
    om, crr = m["om_latest"], m["capital_return_ratio"] or 0.0
    signals = [
        ("Is revenue growing?", _ok(g) and g > 0.03,
         f"{g * 100:+.1f}% a year over {m['rev_years']} years" if _ok(g) else "no revenue history"),
        ("Is it profitable?", _ok(om) and om > 0,
         f"operating margin {om * 100:.1f}%" + (f", {'rising' if (m['om_trend'] or 0) > 0 else 'falling'}"
                                                if _ok(m["om_trend"]) else "") if _ok(om) else "no data"),
        ("Is it returning capital?", crr >= 0.25,
         f"{crr * 100:.0f}% of operating cash flow paid out in dividends and buybacks"),
    ]
    if not _ok(g) or not _ok(om):
        return {"phase": None, "signals": signals, "reason": "Not enough history to place this company.",
                "confidence": "none"}

    near = abs(g - 0.10) < 0.02 or abs(om) < 0.02 or abs(crr - 0.40) < 0.08
    if g < -0.02:
        p, why = 5, "Revenue is shrinking."
    elif om < 0:
        if g >= 0.10 and om >= -0.40:
            p, why = 2, "Revenue is growing fast while the company is still loss-making."
        else:
            p, why = 1, "The company is loss-making without the growth or scale of a hyper-growth business."
    elif crr >= 0.40:
        p, why = 4, "It's profitable and hands a large share of its cash back to shareholders."
    elif g >= 0.10 or (m["om_trend"] or 0) > 0.01:
        p, why = 3, "It's profitable, still growing, and reinvesting most of its cash."
    else:
        p, why = 4, "It's profitable with mature growth, even though it returns little cash."
    return {"phase": p, "signals": signals, "reason": why, "confidence": "low" if near else "normal"}


# ---------------------------------------------------------------- quality checks
_SCORE = {"pass": 1.0, "warn": 0.5, "fail": 0.0}


def _grade(x, good, ok, higher=True):
    if not _ok(x):
        return "na"
    if higher:
        return "pass" if x >= good else "warn" if x >= ok else "fail"
    return "pass" if x <= good else "warn" if x <= ok else "fail"


def _p(x, d=1):
    return "—" if not _ok(x) else f"{x * 100:.{d}f}%"


def run_checks(m: dict, phase: int | None, discount: float) -> list[dict]:
    """Each check: area, name, value, status (pass/warn/fail/na), why it matters."""
    out = []

    def add(area, name, value, status, why):
        out.append({"area": area, "name": name, "value": value, "status": status, "why": why})

    growth_phase = phase in (1, 2)
    g = m["rev_cagr"] if _ok(m["rev_cagr"]) else m["rev_growth_latest"]

    # Moat evidence
    add("Moat", "Gross margin holding up",
        f"{_p(m['gm_latest'])}, {(m['gm_trend'] or 0) * 100:+.1f} pts a year" if _ok(m["gm_latest"]) else "—",
        _grade(m["gm_trend"], -0.005, -0.02),
        "Stable or rising gross margin through cost inflation is the clearest sign of pricing power.")

    # Management and capital allocation
    sc_good, sc_ok = (0.03, 0.06) if growth_phase else (0.0, 0.01) if phase == 4 else (0.005, 0.02)
    add("Management", "Share count", f"{_p(m['share_cagr'])} a year",
        _grade(m["share_cagr"], sc_good, sc_ok, higher=False),
        "A rising share count dilutes your stake. Growth companies get more leeway.")
    sbc_good, sbc_ok = (0.10, 0.20) if growth_phase else (0.05, 0.10)
    add("Management", "Stock-based pay vs revenue", _p(m["sbc_pct_rev"]),
        _grade(m["sbc_pct_rev"], sbc_good, sbc_ok, higher=False),
        "It's a real cost that adjusted earnings hide, and it drives dilution.")
    if not growth_phase:
        add("Management", "Return on invested capital vs discount rate",
            f"{_p(m['roic'])} vs {_p(discount)}",
            _grade(m["roic"], discount + 0.03, discount),
            "Growth only creates value when returns beat the cost of capital.")

    # Growth and profitability, by phase
    if phase == 1:
        add("Growth & profits", "Revenue growth", f"{_p(g)} a year", _grade(g, 0.30, 0.15),
            "A startup has to prove people want the product.")
    if phase == 2:
        add("Growth & profits", "Revenue growth", f"{_p(g)} a year", _grade(g, 0.20, 0.10),
            "Hyper growth should mean growth well above the industry.")
        add("Growth & profits", "Losses narrowing", f"{(m['om_trend'] or 0) * 100:+.1f} pts a year",
            _grade(m["om_trend"], 0.01, 0.0), "Shrinking losses as a share of revenue show the model works.")
    if phase in (1, 2) and m["runway_years"] is not None:
        add("Balance sheet", "Cash runway", f"{m['runway_years']:.1f} years",
            _grade(m["runway_years"], 3, 1.5), "Enough cash to reach the next milestone without a dilutive raise.")
    if phase == 3:
        oc, rc = m["op_income_cagr"], m["rev_cagr"]
        add("Growth & profits", "Operating profit outgrowing revenue", f"{_p(oc)} vs {_p(rc)} a year",
            "na" if not (_ok(oc) and _ok(rc)) else "pass" if oc > rc else "warn" if oc > 0 else "fail",
            "Operating leverage means each extra dollar of sales drops disproportionately to profit.")
        add("Growth & profits", "Operating margin expanding", f"{(m['om_trend'] or 0) * 100:+.1f} pts a year",
            _grade(m["om_trend"], 0.005, -0.005), "Margins should widen as the company scales.")
        add("Growth & profits", "Free cash flow growing", f"{_p(m['fcf_cagr'])} a year",
            "pass" if (m["fcf_cagr"] or 0) > 0 else "warn" if (m["fcf"] or 0) > 0 else "fail",
            "Free cash flow should turn positive and then compound.")
    if phase == 4:
        add("Growth & profits", "Revenue still growing", f"{_p(g)} a year", _grade(g, 0.02, 0.0),
            "Mature is fine; shrinking is the start of decline.")
        if m["dividends"]:
            add("Growth & profits", "Dividend covered by free cash flow",
                f"{m['div_cover']:.1f}x" if _ok(m["div_cover"]) else "—",
                _grade(m["div_cover"], 1.5, 1.0), "A dividend paid from borrowing or reserves isn't safe.")
    if phase == 5:
        add("Balance sheet", "Short-term liquidity",
            f"{m['current_ratio']:.2f}x current ratio" if _ok(m["current_ratio"]) else "—",
            _grade(m["current_ratio"], 1.5, 1.0), "The balance sheet has to outlast the decline.")
        add("Management", "Returning cash, not defending", _p(m["capital_return_ratio"], 0),
            _grade(m["capital_return_ratio"], 0.30, 0.10),
            "In decline, cash handed back usually beats cash spent defending a losing position.")
    if _ok(m["net_income"]) and m["net_income"] > 0:
        add("Growth & profits", "Profits backed by cash", f"{m['cash_conversion']:.2f}x free cash flow / net income"
            if _ok(m["cash_conversion"]) else "—", _grade(m["cash_conversion"], 0.9, 0.6),
            "Earnings that don't turn into cash are a red flag for quality.")

    # Balance sheet, every phase
    if m["net_debt"] <= 0:
        add("Balance sheet", "Debt load", "Net cash", "pass", "More cash than debt.")
    else:
        add("Balance sheet", "Debt load",
            f"{m['net_debt_ebitda']:.1f}x net debt / EBITDA" if _ok(m["net_debt_ebitda"]) else "Net debt, no EBITDA",
            _grade(m["net_debt_ebitda"], 2.0, 3.5, higher=False) if _ok(m["net_debt_ebitda"]) else "fail",
            "Under 2x is comfortable; above 3.5x leaves little room if earnings dip.")
    if m["has_interest"]:
        add("Balance sheet", "Interest coverage",
            f"{m['interest_cover']:.1f}x" if _ok(m["interest_cover"]) else "—",
            _grade(m["interest_cover"], 8, 3), "How many times operating profit covers the interest bill.")
    return out


def quality_score(checks: list[dict]) -> float | None:
    s = [_SCORE[c["status"]] for c in checks if c["status"] in _SCORE]
    return sum(s) / len(s) * 5 if s else None


def valuation_score(upside: float | None) -> float | None:
    """Map -40% … +40% gap to fair value onto 0 … 5."""
    if not _ok(upside):
        return None
    return min(max((upside + 0.4) / 0.8 * 5, 0.0), 5.0)


def business_score(auto: float | None, moat: float | None, mgmt: float | None) -> float | None:
    parts = [(auto, 0.6), (moat, 0.2), (mgmt, 0.2)]
    usable = [(v, w) for v, w in parts if _ok(v)]
    total = sum(w for _, w in usable)
    return sum(v * w for v, w in usable) / total if total else None


def decision(business: float | None, label: str, phase: int | None = None) -> tuple[str, str]:
    """Buy / Watch / Pass, combining business quality with the valuation call."""
    if phase == 5 and _ok(business) and business >= 2.5:
        if label == "Undervalued" and business >= 3.5:
            return "Watch", ("Cheap with a sound balance sheet, but the business is shrinking. Only worth it "
                             "if assets back the price or the decline is cyclical.")
        return "Pass", "A declining business without a clear margin of safety."
    if not _ok(business):
        return "Watch", "Not enough data to judge the business yet."
    if business >= 3.5 and label == "Undervalued":
        return "Buy", "Good business at a price below fair value."
    if business < 2.5:
        if label == "Undervalued":
            return "Pass", "Cheap, but the business scores poorly: a possible value trap."
        return "Pass", "The business scores poorly on the checks that matter for its phase."
    if label == "Overvalued":
        if business >= 3.5:
            return "Watch", "Good business, but the price is ahead of fair value. Wait for a better entry."
        return "Pass", "An average business at a price above fair value."
    if label == "Undervalued":
        return "Watch", "Cheap, but the business is only average. Dig into the weak checks first."
    return "Watch", "Fairly priced. Worth tracking for a better price or improving quality."
