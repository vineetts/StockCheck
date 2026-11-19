"""The valuation method catalogue (SPEC §6.4). Each method returns a value per share or n.a. with
a reason, plus its inputs (as provenance) and the fair multiple used."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.core.methods import dcf as D
from app.core.methods.multiples import FairMultiples
from app.core.metrics import Metrics
from app.core.overrides import Overrides
from app.core.sector import SectorInfo
from app.core.wacc import Discount
from app.data.company import CompanyData
from app.data.provenance import Figure, calc, na, user

METHOD_NAMES = {
    "tam": "Total addressable market (TAM)",
    "ps": "Price to sales (P/S)",
    "pgp": "Price to gross profit (P/GP)",
    "fwd_pe": "Forward P/E",
    "fwd_pfcf": "Forward P/FCF",
    "pe": "Trailing P/E",
    "pfcf": "Trailing P/FCF",
    "dcf": "DCF",
    "reverse_dcf": "Reverse DCF",
    "ev_ebitda": "EV/EBITDA",
    "p_owner": "P/Owner earnings",
    "graham": "Graham number",
    "book": "Book value (P/B)",
    "replacement": "Replacement cost",
    "sotp": "Sum of parts",
    "roe_pb": "ROE-based P/B (banks/insurers)",
}
FCF_METHODS = ("fwd_pfcf", "pfcf", "dcf", "p_owner")


@dataclass
class MethodResult:
    key: str
    value: Figure
    status: str  # ok | na | needs_agent | check_only
    fair_multiple: Figure | None = None
    note: str = ""
    details: dict = field(default_factory=dict)

    @property
    def name(self) -> str:
        return METHOD_NAMES[self.key]

    @property
    def has_value(self) -> bool:
        return self.status == "ok" and self.value.ok


@dataclass
class DcfInputs:
    fcf0: Figure
    growth: Figure
    years: int
    terminal_growth: Figure
    discount: Figure
    net_debt: Figure
    shares: Figure
    fade: bool

    @property
    def usable(self) -> bool:
        return (self.fcf0.ok and self.fcf0.value > 0 and self.shares.ok and self.discount.ok
                and self.terminal_growth.ok and self.discount.value > self.terminal_growth.value)

    def args(self, **changes) -> dict:
        a = dict(fcf0=self.fcf0.value, growth=self.growth.value, years=self.years,
                 terminal_growth=self.terminal_growth.value, discount=self.discount.value,
                 net_debt=self.net_debt.value if self.net_debt.ok else 0.0, shares=self.shares.value,
                 fade=self.fade)
        a.update(changes)
        return a


def growth_estimate(m: Metrics) -> Figure:
    """g used by forward fallbacks: revenue CAGR, else latest revenue growth."""
    return m["rev_cagr"] if m["rev_cagr"].ok else m["rev_growth_latest"]


def build_dcf_inputs(co: CompanyData, m: Metrics, sector: SectorInfo, disc: Discount, cfg: dict,
                     o: Overrides) -> DcfInputs:
    vc = cfg["valuation"]
    ccy = co.currency
    fcf_series = [f for f in co.s("fcf").values() if f.ok]
    base = o.fcf_base or ("mid_cycle" if sector.miner else "latest")
    if base == "mid_cycle" and m.f.get("mid_fcf") is not None:
        fcf0 = m["mid_fcf"]
    elif base == "average3" and fcf_series:
        w = fcf_series[:3]
        fcf0 = calc(sum(f.value for f in w) / len(w), "base FCF", f"average of latest {len(w)} years", w,
                    unit=ccy)
    else:
        fcf0 = m["fcf"]
    lo, hi = vc["dcf_growth_min"], vc["dcf_growth_max"]
    if o.dcf_growth is not None:
        growth = user(o.dcf_growth, "DCF early-years growth", "pct")
    elif m["fcf_cagr"].ok:
        growth = calc(min(max(m.val("fcf_cagr"), lo), hi), "DCF early-years growth",
                      f"historical FCF CAGR clamped to {lo:.0%}–{hi:.0%}", [m["fcf_cagr"]], unit="pct")
    elif m["rev_cagr"].ok:
        growth = calc(min(max(m.val("rev_cagr"), lo), hi), "DCF early-years growth",
                      f"revenue CAGR clamped to {lo:.0%}–{hi:.0%} (FCF CAGR not available)",
                      [m["rev_cagr"]], unit="pct")
    else:
        growth = calc(disc.terminal_growth.value, "DCF early-years growth",
                      "terminal growth (no usable growth history)", [disc.terminal_growth], unit="pct")
    return DcfInputs(fcf0, growth, o.dcf_years or vc["dcf_years"], disc.terminal_growth, disc.rate,
                     m["net_debt"], co.shares, vc["dcf_fade"] if o.dcf_fade is None else o.dcf_fade)


def _mult(key: str, base: Figure, fm: Figure, base_label: str, ccy: str, note: str = "",
          estimate: str | None = None) -> MethodResult:
    if not base.ok:
        return MethodResult(key, na(METHOD_NAMES[key], f"{base_label} not available ({base.reason})", unit=ccy),
                            "na", fm)
    if base.value <= 0:
        return MethodResult(key, na(METHOD_NAMES[key], f"{base_label} is zero or negative", unit=ccy), "na", fm)
    v = calc(base.value * fm.value, METHOD_NAMES[key], f"{base_label} × {fm.label}", [base, fm], unit=ccy,
             estimate=estimate)
    return MethodResult(key, v, "ok", fm, note)


def run_methods(co: CompanyData, m: Metrics, sector: SectorInfo, disc: Discount, fair: FairMultiples,
                dcf_in: DcfInputs, cfg: dict) -> dict[str, MethodResult]:
    ccy = co.currency
    sh = co.shares
    out: dict[str, MethodResult] = {}
    g = growth_estimate(m)

    def ps(f: Figure, label: str) -> Figure:
        return calc(f.value / sh.value if f.ok and sh.ok and sh.value > 0 else None, label,
                    f"{f.label} ÷ shares outstanding", [f, sh], unit=ccy)

    # Agent-dependent methods (Phase 3)
    for key in ("tam", "replacement", "sotp"):
        out[key] = MethodResult(key, na(METHOD_NAMES[key], "needs agent (available from Phase 3)", unit=ccy),
                                "needs_agent")

    out["ps"] = _mult("ps", m["rev_ps"], fair.get("ps"), "revenue per share", ccy)
    out["pgp"] = _mult("pgp", m["gp_ps"], fair.get("pgp"), "gross profit per share", ccy)

    # Earnings bases: mid-cycle for miners (§6.5.4)
    if sector.miner and m.f.get("mid_net_income") is not None:
        eps = ps(m["mid_net_income"], "EPS (mid-cycle)")
        fcfps = ps(m["mid_fcf"], "FCF per share (mid-cycle)")
        ebitda = m["mid_ebitda"]
        cyc = "mid-cycle earnings (cyclical)"
    else:
        eps, fcfps, ebitda, cyc = m["eps"], m["fcf_ps"], m["ebitda"], ""

    # Forward P/E: consensus forward EPS, else EPS × (1 + g) labelled estimate
    if co.forward_eps.ok:
        out["fwd_pe"] = _mult("fwd_pe", co.forward_eps, fair.get("fwd_pe"), "forward EPS (consensus)", ccy)
    else:
        f_eps = calc(eps.value * (1 + g.value) if eps.ok and g.ok else None, "forward EPS (estimate)",
                     "EPS × (1 + revenue growth)", [eps, g], unit=ccy,
                     estimate="no consensus: EPS × (1 + g)")
        out["fwd_pe"] = _mult("fwd_pe", f_eps, fair.get("fwd_pe"), "forward EPS (estimate)", ccy,
                              "No consensus forward EPS: fallback EPS × (1 + g).",
                              estimate="fallback forward EPS")
    f_fcf = calc(fcfps.value * (1 + g.value) if fcfps.ok and g.ok else None, "forward FCF per share (estimate)",
                 "FCF per share × (1 + revenue growth)", [fcfps, g], unit=ccy,
                 estimate="FCF × (1 + g)")
    out["fwd_pfcf"] = _mult("fwd_pfcf", f_fcf, fair.get("pfcf"), "forward FCF per share (estimate)", ccy,
                            "Forward FCF is a fallback estimate: FCF × (1 + g). Fair multiple: peer trailing P/FCF.",
                            estimate="fallback forward FCF")
    out["pe"] = _mult("pe", eps, fair.get("pe"), "EPS", ccy, cyc)
    out["pfcf"] = _mult("pfcf", fcfps, fair.get("pfcf"), "FCF per share", ccy, cyc)
    out["p_owner"] = _mult("p_owner", m["owner_ps"], fair.get("pfcf"), "owner earnings per share", ccy,
                           "Fair multiple: peer P/FCF median as proxy.")

    # EV/EBITDA, floored at zero equity (limited liability)
    fm = fair.get("ev_ebitda")
    nd = m["net_debt"]
    if not ebitda.ok or ebitda.value <= 0:
        out["ev_ebitda"] = MethodResult("ev_ebitda", na(METHOD_NAMES["ev_ebitda"], "EBITDA not available or not positive",
                                                       unit=ccy), "na", fm)
    elif not sh.ok:
        out["ev_ebitda"] = MethodResult("ev_ebitda", na(METHOD_NAMES["ev_ebitda"], "share count missing", unit=ccy),
                                        "na", fm)
    else:
        raw = (ebitda.value * fm.value - (nd.value if nd.ok else 0.0)) / sh.value
        out["ev_ebitda"] = MethodResult("ev_ebitda", calc(max(raw, 0.0), METHOD_NAMES["ev_ebitda"],
                                                          "(EBITDA × fair EV/EBITDA − net debt) ÷ shares, floored at 0",
                                                          [ebitda, fm, nd, sh], unit=ccy),
                                        "ok", fm, ("Implied equity value is negative; floored at zero."
                                                   if raw < 0 else cyc))

    # Graham number
    bv = m["bvps"]
    if eps.ok and bv.ok and eps.value > 0 and bv.value > 0:
        out["graham"] = MethodResult("graham", calc((22.5 * eps.value * bv.value) ** 0.5, METHOD_NAMES["graham"],
                                                    "√(22.5 × EPS × BVPS)", [eps, bv], unit=ccy), "ok", None, cyc)
    else:
        out["graham"] = MethodResult("graham", na(METHOD_NAMES["graham"], "EPS or book value per share is not positive",
                                                  unit=ccy), "na")

    out["book"] = _mult("book", bv, fair.get("pb"), "book value per share", ccy,
                        "Book value used as a NAV proxy." if sector.reit else "")

    # DCF
    if not dcf_in.usable:
        why = (f"FCF not available ({dcf_in.fcf0.reason})" if not dcf_in.fcf0.ok else
               "FCF not positive" if dcf_in.fcf0.value <= 0 else
               "share count missing" if not sh.ok else "discount rate must exceed terminal growth")
        out["dcf"] = MethodResult("dcf", na("DCF", why, unit=ccy), "na")
        out["reverse_dcf"] = MethodResult("reverse_dcf", na("Reverse DCF", why, unit="pct"), "check_only")
    else:
        res = D.dcf(**dcf_in.args())
        per = res["per_share"]
        val = calc(max(per, 0.0), "DCF", "two-stage FCF DCF at the discount rate, growth fading to terminal; "
                   "minus net debt; ÷ shares", [dcf_in.fcf0, dcf_in.growth, dcf_in.terminal_growth,
                                                 dcf_in.discount, dcf_in.net_debt, sh], unit=ccy)
        vc = cfg["valuation"]
        grid = D.sensitivity(**dcf_in.args(), d_steps=tuple(vc["sensitivity_discount_steps"]),
                             g_steps=tuple(vc["sensitivity_tg_steps"]))
        out["dcf"] = MethodResult("dcf", val, "ok", None,
                                  "Equity value negative; floored at zero." if per < 0 else "",
                                  {"workings": res, "grid": grid})
        rargs = dcf_in.args()
        rargs.pop("growth")
        rev = D.reverse_dcf(co.price.value, **rargs, lo=vc["reverse_dcf_low"],
                            hi=vc["reverse_dcf_high"]) if co.price.ok else None
        if rev is None:
            out["reverse_dcf"] = MethodResult("reverse_dcf", na("Reverse DCF", "price not available", unit="pct"),
                                              "check_only")
        else:
            note = {"low": "Even −50% a year would value it above the price.",
                    "high": "The price needs more than 100% growth a year."}.get(rev["bound"], "")
            out["reverse_dcf"] = MethodResult(
                "reverse_dcf", calc(rev["growth"], "growth the price assumes",
                                    "bisection on early-years growth so DCF = price", [co.price, dcf_in.fcf0,
                                                                                      dcf_in.discount], unit="pct"),
                "check_only", None, note, {"bound": rev["bound"]})

    # Banks/insurers: ROE-based P/B (Gordon-style, fair P/B = ROE ÷ cost of equity)
    if sector.financial:
        roe = m["roe"]
        if roe.ok and roe.value > 0 and bv.ok and bv.value > 0:
            fpb = calc(roe.value / disc.ke.value, "fair P/B (ROE ÷ cost of equity)", "ROE ÷ cost of equity",
                       [roe, disc.ke], unit="x")
            out["roe_pb"] = MethodResult("roe_pb", calc(bv.value * fpb.value, METHOD_NAMES["roe_pb"],
                                                        "BVPS × ROE ÷ cost of equity", [bv, fpb], unit=ccy),
                                         "ok", fpb)
        else:
            out["roe_pb"] = MethodResult("roe_pb", na(METHOD_NAMES["roe_pb"], "needs positive ROE and book value",
                                                      unit=ccy), "na")
        for key in FCF_METHODS:  # §6.5.4: FCF methods replaced for banks and insurers
            out[key] = MethodResult(key, na(METHOD_NAMES[key], "not meaningful for banks and insurers", unit=ccy),
                                    "na", out[key].fair_multiple, details=out[key].details)
    else:
        out["roe_pb"] = MethodResult("roe_pb", na(METHOD_NAMES["roe_pb"], "banks and insurers only", unit=ccy), "na")
    return out

