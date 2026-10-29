"""Financial metrics from statements, all with provenance (SPEC §6.2).

Series are {period: Figure}, newest first. Every scalar is a Figure whose inputs are the
statement figures it was computed from.
"""
from __future__ import annotations

from statistics import mean, pstdev

from app.core.sector import SectorInfo
from app.data.company import CompanyData
from app.data.provenance import Figure, Series, calc, latest, na, user, values


class Metrics:
    def __init__(self):
        self.f: dict[str, Figure] = {}
        self.series: dict[str, Series] = {}
        self.flags: dict[str, bool] = {}

    def __getitem__(self, key: str) -> Figure:
        return self.f.get(key) or na(key, "not computed")

    def val(self, key: str) -> float | None:
        f = self.f.get(key)
        return f.value if f is not None else None

    def set(self, key: str, f: Figure) -> Figure:
        self.f[key] = f
        return f


# ---------------------------------------------------------------------- helpers
def cagr_values(newest_first: list[float]) -> float | None:
    s = [x for x in newest_first if x is not None]
    if len(s) < 2 or s[0] <= 0 or s[-1] <= 0:
        return None
    return (s[0] / s[-1]) ** (1 / (len(s) - 1)) - 1


def cagr(series: Series, label: str, max_span: int | None = None, unit: str = "pct") -> Figure:
    figs = [f for f in series.values() if f.ok]
    if max_span:
        figs = figs[: max_span + 1]
    if len(figs) < 2:
        return na(label, "needs at least two years of data", unit=unit)
    v = cagr_values([f.value for f in figs])
    years = len(figs) - 1
    return calc(v, label, f"(newest ÷ oldest)^(1/{years}) − 1 over {years} years", [figs[0], figs[-1]],
                unit=unit, reason_if_missing=None if v is not None else
                "start or end value is zero or negative, so a growth rate is not meaningful")


def yoy(series: Series, label: str) -> Figure:
    figs = [f for f in series.values() if f.ok]
    if len(figs) < 2:
        return na(label, "needs at least two years of data", unit="pct")
    v = figs[0].value / figs[1].value - 1 if figs[1].value > 0 else None
    return calc(v, label, "latest ÷ prior year − 1", figs[:2], unit="pct",
                reason_if_missing=None if v is not None else "prior-year value is zero or negative")


def ratio_series(num: Series, den: Series, label: str, formula: str) -> Series:
    out = {}
    for p, n in num.items():
        d = den.get(p)
        if n.ok and d is not None and d.ok and d.value:
            out[p] = calc(n.value / d.value, label, formula, [n, d], unit="pct", period=p)
    return out


def trend(series: Series, label: str) -> Figure:
    """Average change per year, newest minus oldest, in points (fractions)."""
    figs = [f for f in series.values() if f.ok]
    if len(figs) < 2:
        return na(label, "needs at least two years of data", unit="pts")
    return calc((figs[0].value - figs[-1].value) / (len(figs) - 1), label,
                f"(newest − oldest) ÷ {len(figs) - 1} years", [figs[0], figs[-1]], unit="pts")


def stdev(series: Series, label: str) -> Figure:
    figs = [f for f in series.values() if f.ok]
    if len(figs) < 2:
        return na(label, "needs at least two years of data", unit="pts")
    return calc(pstdev([f.value for f in figs]), label, "population standard deviation", figs, unit="pts")


def _latest(series: Series, label: str, unit: str = "") -> Figure:
    f = latest(series)
    return f if f is not None else na(label, "not reported by the data source", unit=unit)


def _avg(series: Series, label: str, unit: str) -> Figure:
    figs = [f for f in series.values() if f.ok]
    if not figs:
        return na(label, "not reported by the data source", unit=unit)
    return calc(mean(f.value for f in figs), label, f"average of {len(figs)} years (mid-cycle)", figs,
                unit=unit, estimate="mid-cycle average of available years")


# ---------------------------------------------------------------------- main
def compute_metrics(co: CompanyData, cfg: dict, sector: SectorInfo,
                    maintenance_capex_override: float | None = None) -> Metrics:
    mc = cfg["metrics"]
    m = Metrics()
    ccy = co.currency
    s = co.s
    rev = s("revenue")

    m.series["revenue"] = rev
    m.series["operating_income"] = s("operating_income")
    m.series["shares"] = s("shares")
    m.series["gross_margin"] = ratio_series(s("gross_profit"), rev, "gross margin", "gross profit ÷ revenue")
    m.series["op_margin"] = ratio_series(s("operating_income"), rev, "operating margin",
                                         "operating income ÷ revenue")
    m.series["fcf_margin"] = ratio_series(s("fcf"), rev, "FCF margin", "free cash flow ÷ revenue")
    m.series["net_margin"] = ratio_series(s("net_income"), rev, "net margin", "net income ÷ revenue")

    m.set("years", calc(co.income_years, "years of history", "count of income-statement years", [],
                        unit="years"))
    span = mc["cagr_max_span_years"]
    m.set("rev_cagr", cagr(rev, "revenue CAGR", span))
    m.set("rev_growth_latest", yoy(rev, "revenue growth (latest year)"))
    m.set("op_income_cagr", cagr(s("operating_income"), "operating income CAGR"))
    m.set("fcf_cagr", cagr(s("fcf"), "FCF CAGR"))
    m.set("share_cagr", cagr(s("shares"), "share-count CAGR"))

    for key, name in (("gross_margin", "gross margin"), ("op_margin", "operating margin"),
                      ("fcf_margin", "FCF margin"), ("net_margin", "net margin")):
        m.set(f"{key}_latest", _latest(m.series[key], f"{name} (latest)", "pct"))
        m.set(f"{key}_trend", trend(m.series[key], f"{name} trend"))
    m.set("gross_margin_sd", stdev(m.series["gross_margin"], "gross margin standard deviation"))
    m.set("op_margin_sd", stdev(m.series["op_margin"], "operating margin standard deviation"))

    # Effective tax rate, clamped
    pre, tax = _latest(s("pretax_income"), "pretax income", ccy), _latest(s("tax_provision"), "tax", ccy)
    if pre.ok and tax.ok and pre.value > 0 and pre.prov.period == tax.prov.period:
        raw = tax.value / pre.value
        m.set("tax_rate", calc(min(max(raw, mc["tax_rate_min"]), mc["tax_rate_max"]), "effective tax rate",
                               f"tax ÷ pretax income, clamped {mc['tax_rate_min']:.0%}–{mc['tax_rate_max']:.0%}",
                               [tax, pre], unit="pct"))
    else:
        m.set("tax_rate", calc(mc["tax_rate_default"], "effective tax rate",
                               f"default {mc['tax_rate_default']:.0%}: pretax income not positive or missing",
                               [pre, tax], unit="pct", estimate="configured default"))
    t = m.val("tax_rate")

    # Latest balance-sheet and flow values
    names = {"revenue": "revenue", "gross_profit": "gross profit", "operating_income": "operating income",
             "net_income": "net income", "ocf": "operating cash flow", "fcf": "free cash flow",
             "capex": "capex", "sbc": "stock-based comp", "dividends": "dividends paid",
             "buybacks": "buybacks", "debt": "total debt", "cash": "cash", "equity": "equity",
             "invested_capital": "invested capital", "current_assets": "current assets",
             "current_liabilities": "current liabilities", "interest_expense": "interest expense",
             "depreciation": "depreciation & amortisation", "ebitda": "EBITDA"}
    L = {k: _latest(s(k), v, ccy) for k, v in names.items()}
    if not L["ebitda"].ok and co.ebitda_ttm.ok:
        L["ebitda"] = co.ebitda_ttm
    for k, f in L.items():
        m.set(k, f)

    # ROIC = operating income × (1 − tax) ÷ invested capital (fallback equity + debt − cash)
    def invested_for(period: str | None) -> Figure:
        ic = s("invested_capital").get(period) if period else None
        if ic is not None and ic.ok:
            return ic
        eq, dbt, csh = (s(c).get(period) if period else None for c in ("equity", "debt", "cash"))
        if eq is not None and eq.ok:
            parts = [eq] + [x for x in (dbt, csh) if x is not None and x.ok]
            v = eq.value + (dbt.value if dbt is not None and dbt.ok else 0) - (csh.value if csh is not None and csh.ok else 0)
            return calc(v, "invested capital", "equity + debt − cash", parts, unit=ccy, period=period)
        return na("invested capital", "no invested capital or equity reported", unit=ccy)

    roic_series = {}
    for p, oi in s("operating_income").items():
        ic = invested_for(p)
        if oi.ok and ic.ok and ic.value > 0:
            roic_series[p] = calc(oi.value * (1 - t) / ic.value, "ROIC", "operating income × (1 − tax) ÷ invested capital",
                                  [oi, m["tax_rate"], ic], unit="pct", period=p)
    m.series["roic"] = roic_series
    m.set("roic", _latest(roic_series, "ROIC", "pct") if roic_series else
          na("ROIC", "needs operating income and positive invested capital", unit="pct"))

    # Debt measures
    debt_v = L["debt"].value if L["debt"].ok else 0.0
    cash_v = L["cash"].value if L["cash"].ok else 0.0
    if L["debt"].ok or L["cash"].ok:
        nd = m.set("net_debt", calc(debt_v - cash_v, "net debt", "total debt − cash", [L["debt"], L["cash"]],
                                    unit=ccy, note=None if L["debt"].ok and L["cash"].ok else
                                    "a missing debt or cash figure was treated as zero"))
    else:
        nd = m.set("net_debt", na("net debt", "no debt or cash reported", unit=ccy))
    eb = L["ebitda"]
    m.set("net_debt_ebitda", calc(nd.value / eb.value if nd.ok and eb.ok and eb.value > 0 else None,
                                  "net debt ÷ EBITDA", "net debt ÷ EBITDA", [nd, eb], unit="x",
                                  reason_if_missing="needs net debt and positive EBITDA"))
    ie, oi = L["interest_expense"], L["operating_income"]
    m.flags["has_interest"] = ie.ok and abs(ie.value) > 0
    m.set("interest_cover", calc(oi.value / abs(ie.value) if oi.ok and m.flags["has_interest"] else None,
                                 "interest cover", "operating income ÷ |interest expense|", [oi, ie], unit="x"))

    # Cash and capital return
    r0, ni, fcf, ocf = L["revenue"], L["net_income"], L["fcf"], L["ocf"]
    sbc = L["sbc"]
    m.set("sbc_pct_rev", calc(sbc.value / r0.value if sbc.ok and r0.ok and r0.value > 0 else None,
                              "SBC % revenue", "stock-based comp ÷ revenue", [sbc, r0], unit="pct"))
    m.set("cash_conversion", calc(fcf.value / ni.value if fcf.ok and ni.ok and ni.value > 0 else None,
                                  "cash conversion", "FCF ÷ net income", [fcf, ni], unit="ratio",
                                  reason_if_missing="needs FCF and positive net income"))
    div = abs(L["dividends"].value) if L["dividends"].ok else 0.0
    buy = abs(L["buybacks"].value) if L["buybacks"].ok else 0.0
    m.flags["dividend_payer"] = div > 0
    m.set("capital_return_ratio", calc((div + buy) / ocf.value if ocf.ok and ocf.value > 0 else None,
                                       "capital-return ratio", "(dividends + buybacks) ÷ operating cash flow",
                                       [L["dividends"], L["buybacks"], ocf], unit="pct",
                                       reason_if_missing="needs positive operating cash flow"))
    m.set("div_cover", calc(fcf.value / div if div and fcf.ok else None, "dividend cover",
                            "FCF ÷ dividends", [fcf, L["dividends"]], unit="x",
                            reason_if_missing="no dividend paid" if not div else None))
    ca, cl = L["current_assets"], L["current_liabilities"]
    m.set("current_ratio", calc(ca.value / cl.value if ca.ok and cl.ok and cl.value > 0 else None,
                                "current ratio", "current assets ÷ current liabilities", [ca, cl], unit="x"))
    burning = fcf.ok and fcf.value < 0
    m.flags["burning_cash"] = burning
    m.set("runway_years", calc(cash_v / -fcf.value if burning and cash_v > 0 else None, "cash runway",
                               "cash ÷ annual cash burn (−FCF)", [L["cash"], fcf], unit="years",
                               reason_if_missing="not burning cash" if not burning else None))
    g_latest = m["rev_growth_latest"]
    fm = m["fcf_margin_latest"]
    m.set("rule_of_40", calc((g_latest.value + fm.value) * 100 if g_latest.ok and fm.ok else None,
                             "Rule of 40", "revenue growth % + FCF margin %", [g_latest, fm], unit="score"))

    # Owner earnings = net income + D&A − maintenance capex (≈ D&A unless overridden)
    da = L["depreciation"]
    if maintenance_capex_override is not None:
        mcx = user(maintenance_capex_override, "maintenance capex", unit=ccy)
    else:
        mcx = calc(da.value if da.ok else None, "maintenance capex", "approximated as D&A", [da], unit=ccy,
                   estimate="maintenance capex approximated as D&A")
    m.set("owner_earnings", calc(ni.value + da.value - mcx.value if ni.ok and da.ok and mcx.ok else None,
                                 "owner earnings", "net income + D&A − maintenance capex", [ni, da, mcx],
                                 unit=ccy))

    # Per-share values (current share count)
    sh = co.shares
    def per_share(key: str, src: Figure, label: str) -> Figure:
        return m.set(key, calc(src.value / sh.value if src.ok and sh.ok and sh.value > 0 else None,
                               label, f"{src.label} ÷ shares outstanding", [src, sh], unit=ccy))
    per_share("eps", ni, "EPS")
    per_share("bvps", L["equity"], "book value per share")
    per_share("fcf_ps", fcf, "FCF per share")
    per_share("rev_ps", r0, "revenue per share")
    per_share("gp_ps", L["gross_profit"], "gross profit per share")
    per_share("owner_ps", m["owner_earnings"], "owner earnings per share")
    m.set("roe", calc(ni.value / L["equity"].value if ni.ok and L["equity"].ok and L["equity"].value > 0 else None,
                      "return on equity", "net income ÷ equity", [ni, L["equity"]], unit="pct"))

    # REIT: FFO ≈ net income + D&A (labelled estimate)
    m.set("ffo", calc(ni.value + da.value if ni.ok and da.ok else None, "FFO", "net income + D&A",
                      [ni, da], unit=ccy, estimate="FFO approximated as net income + D&A"))

    # Miners: mid-cycle values
    if sector.miner:
        m.set("mid_net_income", _avg(s("net_income"), "net income (mid-cycle)", ccy))
        m.set("mid_fcf", _avg(s("fcf"), "free cash flow (mid-cycle)", ccy))
        m.set("mid_ebitda", _avg(s("ebitda"), "EBITDA (mid-cycle)", ccy))

    # History flags used by dividend safety and MoS
    ni_vals = values(s("net_income"))
    if ni_vals:
        m.flags["any_loss_year"] = any(v < 0 for v in ni_vals)
    dps = {}
    for p, d in s("dividends").items():
        shp = s("shares").get(p)
        if d.ok and shp is not None and shp.ok and shp.value > 0:
            dps[p] = calc(abs(d.value) / shp.value, "dividend per share", "dividends ÷ shares", [d, shp],
                          unit=ccy, period=p)
    m.series["dps"] = dps
    m.series["fcf"] = s("fcf")
    m.series["dividends"] = s("dividends")
    return m
