"""Metrics from statements, all as provenance-carrying figures (SPEC §6.2).

"Latest" always means the newest annual period that has revenue. Every other latest
value must come from that same period, so figures from different years never mix.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from statistics import mean, pstdev

from app.core.sector import is_bank_or_insurer, is_commodity, is_reit, is_software
from app.data.company import Company, Series
from app.data.provenance import Figure, calc, missing


@dataclass
class Metrics:
    period: str                                     # base annual period, "" when none
    values: dict[str, Figure]
    series: dict[str, Series]
    is_bank: bool = False
    is_reit: bool = False
    is_commodity: bool = False
    is_software: bool = False
    missing_inputs: list[str] = field(default_factory=list)
    op_income_conflict: str = ""                    # set when the source contradicts itself on operating profit
    ebit_used: bool = False                         # the conflict was settled by using EBIT (DECISIONS.md, entry 28)

    def __getitem__(self, key: str) -> Figure:
        return self.values[key]

    def v(self, key: str) -> float | None:
        return self.values[key].value


# ---------------------------------------------------------------- helpers
def years_between(newer: str, older: str) -> float:
    """Whole years when the gap is within three weeks of one, so 52/53-week years count as one."""
    exact = (date.fromisoformat(newer) - date.fromisoformat(older)).days / 365.25
    return float(round(exact)) if abs(exact - round(exact)) < 0.06 else exact


def _ends(s: Series):
    items = list(s.items())
    return (items[0], items[-1]) if len(items) >= 2 else None


def series_cagr(s: Series, name: str) -> Figure:
    """Compound growth from the oldest to the newest value; both must be positive."""
    ends = _ends(s)
    if not ends:
        return missing(f"needs at least two years of {name}")
    (p1, new), (p0, old) = ends
    formula = f"({name} {p1} / {name} {p0}) ^ (1 / years) - 1"
    inputs = {f"{name} {p1}": new, f"{name} {p0}": old}
    if new.value <= 0 or old.value <= 0:
        return calc(None, formula, inputs, reason=f"{name} was zero or negative at the start or end of the period")
    return calc((new.value / old.value) ** (1 / years_between(p1, p0)) - 1, formula, inputs, period=f"{p0} to {p1}")


def series_trend(s: Series, name: str) -> Figure:
    """Average change per year between the oldest and newest value."""
    ends = _ends(s)
    if not ends:
        return missing(f"needs at least two years of {name}")
    (p1, new), (p0, old) = ends
    return calc((new.value - old.value) / years_between(p1, p0), f"({name} {p1} - {name} {p0}) / years",
                {f"{name} {p1}": new, f"{name} {p0}": old}, period=f"{p0} to {p1}")


def ratio_series(top: Series, bottom: Series, a: str, b: str) -> Series:
    return {p: calc(top[p].value / bottom[p].value, f"{a} / {b}", {a: top[p], b: bottom[p]}, period=p)
            for p in top if p in bottom and bottom[p].value > 0}


def series_average(s: Series, name: str) -> Figure:
    if not s:
        return missing(f"no {name} reported")
    return calc(mean(f.value for f in s.values()), f"average {name} over {len(s)} years",
                {f"{name} {p}": f for p, f in s.items()}, period=f"{min(s)} to {max(s)}")


# ---------------------------------------------------------------- metrics
def compute(c: Company, cfg: dict, maintenance_capex: float | None = None) -> Metrics:
    S = dict(c.series)
    vc = cfg["valuation"]
    bank, reit = is_bank_or_insurer(c.industry, cfg), is_reit(c.industry, cfg)
    if bank and not S.get("operating_income"):
        # Banks rarely report operating income; pre-tax profit is the nearest equivalent.
        S["operating_income"] = {p: f.with_(estimate="pre-tax profit used as operating income for a bank or insurer")
                                 for p, f in S.get("pretax_income", {}).items()}
    get = lambda k: S.get(k) or {}
    revenue = get("revenue")
    base = next(iter(revenue), "")

    def at(key: str, label: str = "") -> Figure:
        label = label or key.replace("_", " ")
        if not base:
            return missing("no annual revenue reported")
        return get(key).get(base) or missing(f"{label} not reported for {base}")

    def div(a: Figure, b: Figure, an: str, bn: str, *, positive=True, reason="") -> Figure:
        ok = a.ok and b.ok and (b.value > 0 if positive else b.value != 0)
        if a.ok and b.ok and not ok:
            reason = reason or f"{bn} is zero or negative"
        return calc(a.value / b.value if ok else None, f"{an} / {bn}", {an: a, bn: b},
                    reason="" if ok or not (a.ok and b.ok) else reason, period=base)

    conflict = _conflict(at("operating_income"), at("ebit"), at("op_income_reported"))
    ebit_used = bool(conflict) and _ebit_is_plausible(c, at("ebit"), at("revenue"), cfg)
    if ebit_used:
        # Every year, so that trends never mix two definitions.
        S["operating_income"] = {p: f.with_(estimate="EBIT used, because Yahoo's operating income contradicts it")
                                 for p, f in get("ebit").items()}

    margins = {
        "gross_margin": ratio_series(get("gross_profit"), revenue, "gross profit", "revenue"),
        "op_margin": ratio_series(get("operating_income"), revenue, "operating income", "revenue"),
        "fcf_margin": ratio_series(get("fcf"), revenue, "free cash flow", "revenue"),
        "net_margin": ratio_series(get("net_income"), revenue, "net income", "revenue"),
    }
    m: dict[str, Figure] = {}
    latest = lambda s, name: s.get(base) or missing(f"{name} not available for {base or 'any year'}")

    rev, op, ni, fcf, ocf = (at(k) for k in ("revenue", "operating_income", "net_income", "fcf", "ocf"))
    ebitda, debt, cash, equity = (at(k) for k in ("ebitda", "debt", "cash", "equity"))
    shares = c.fact("shares")
    m.update(revenue=rev, operating_income=op, net_income=ni, fcf=fcf, ocf=ocf, ebitda=ebitda, debt=debt,
             cash=cash, equity=equity, shares=shares, gross_profit=at("gross_profit"))

    m["history_years"] = calc(len(revenue), "number of annual periods with revenue")
    m["revenue_cagr"] = series_cagr(revenue, "revenue")
    ps = list(revenue)
    m["revenue_yoy"] = (series_cagr({p: revenue[p] for p in ps[:2]}, "revenue") if len(ps) >= 2
                        else missing("needs at least two years of revenue"))
    m["growth"] = m["revenue_cagr"] if m["revenue_cagr"].ok else m["revenue_yoy"]
    m["op_income_cagr"] = series_cagr(get("operating_income"), "operating income")
    m["fcf_cagr"] = series_cagr(get("fcf"), "free cash flow")
    m["share_cagr"] = series_cagr(get("shares"), "share count")

    for key, name in (("gross_margin", "gross margin"), ("op_margin", "operating margin"),
                      ("fcf_margin", "FCF margin"), ("net_margin", "net margin")):
        m[key] = latest(margins[key], name)
        m[key + "_trend"] = series_trend(margins[key], name)
        vals = margins[key]
        m[key + "_stdev"] = (calc(pstdev(f.value for f in vals.values()), f"standard deviation of {name}",
                                  {f"{name} {p}": f for p, f in vals.items()}) if len(vals) >= 2
                             else missing(f"needs at least two years of {name}"))

    pre, tax = at("pretax_income"), at("tax_provision")
    if pre.ok and tax.ok and pre.value > 0:
        m["tax_rate"] = calc(min(max(tax.value / pre.value, 0.0), vc["max_tax"]),
                             f"tax / pre-tax income, limited to 0-{vc['max_tax']:.0%}",
                             {"tax": tax, "pre-tax income": pre}, period=base)
    else:
        m["tax_rate"] = Figure(vc["default_tax"], source="config default", field="valuation.default_tax",
                               estimate="effective rate not available, default used")

    # Return on invested capital, per year
    roic: Series = {}
    for p, o in get("operating_income").items():
        inv = get("invested_capital").get(p)
        if inv is None and all(p in get(k) for k in ("equity", "debt", "cash")):
            e, d, k = (get(x)[p] for x in ("equity", "debt", "cash"))
            inv = calc(e.value + d.value - k.value, "equity + debt - cash", {"equity": e, "debt": d, "cash": k}, period=p)
        if inv is not None and inv.value > 0:
            roic[p] = calc(o.value * (1 - m["tax_rate"].value) / inv.value, "operating income x (1 - tax) / invested capital",
                           {"operating income": o, "tax rate": m["tax_rate"], "invested capital": inv}, period=p)
    not_for_banks = "not meaningful for banks and insurers"
    if bank:
        roic = {}
    m["roic"] = missing(not_for_banks) if bank else latest(roic, "return on invested capital")
    m["roe"] = div(ni, equity, "net income", "equity")

    m["net_debt"] = calc(debt.value - cash.value if debt.ok and cash.ok else None, "debt - cash",
                         {"debt": debt, "cash": cash}, period=base)
    m["net_debt_ebitda"] = missing(not_for_banks) if bank else div(m["net_debt"], ebitda, "net debt", "EBITDA")
    interest = at("interest_expense")
    m["interest_expense"] = interest
    m["interest_cover"] = missing(not_for_banks) if bank else calc(
        op.value / abs(interest.value) if op.ok and interest.ok and interest.value else None,
        "operating income / interest expense", {"operating income": op, "interest expense": interest}, period=base)
    m["sbc_revenue"] = div(at("sbc", "stock-based compensation"), rev, "stock-based compensation", "revenue")
    m["cash_conversion"] = missing(not_for_banks) if bank else div(fcf, ni, "free cash flow", "net income")

    paid, bought = _abs(at("dividends")), _abs(at("buybacks"))
    m["dividends"], m["buybacks"] = paid, bought
    m["capital_return_ratio"] = calc(
        (paid.value + bought.value) / ocf.value if paid.ok and bought.ok and ocf.ok and ocf.value > 0 else None,
        "(dividends + buybacks) / operating cash flow",
        {"dividends": paid, "buybacks": bought, "operating cash flow": ocf}, period=base,
        reason="operating cash flow is zero or negative" if ocf.ok and ocf.value <= 0 else "")
    m["current_ratio"] = div(at("current_assets"), at("current_liabilities"), "current assets", "current liabilities")
    burning = fcf.ok and fcf.value < 0
    m["runway"] = calc(cash.value / -fcf.value if burning and cash.ok else None, "cash / annual cash burn",
                       {"cash": cash, "free cash flow": fcf}, period=base,
                       reason="" if burning or not fcf.ok else "the company is not burning cash")
    m["rule_of_40"] = calc(m["growth"].value + m["fcf_margin"].value if m["growth"].ok and m["fcf_margin"].ok else None,
                           "revenue growth + FCF margin", {"revenue growth": m["growth"], "FCF margin": m["fcf_margin"]},
                           period=base)

    # Owner earnings and FFO, per year so miners can use a mid-cycle average
    owner, ffo = {}, {}
    for p, n in get("net_income").items():
        da = get("da").get(p)
        if da is None:
            continue
        if maintenance_capex is None:
            capex = da.with_(estimate="maintenance capex approximated as depreciation and amortisation")
        else:
            capex = Figure(maintenance_capex, source="your override", field="maintenance capex")
        owner[p] = calc(n.value + da.value - capex.value, "net income + D&A - maintenance capex",
                        {"net income": n, "D&A": da, "maintenance capex": capex}, period=p)
        gain = get("gain_on_sale").get(p)       # reported as a negative adjustment in the cash flow statement
        ffo[p] = calc(n.value + da.value + (gain.value if gain else 0), "net income + D&A - gains on sale",
                      {"net income": n, "D&A": da, **({"gain adjustment": gain} if gain else {})}, period=p,
                      estimate="funds from operations derived from the statements, not the company's own figure")
    m["owner_earnings"] = latest(owner, "owner earnings")
    m["ffo"] = latest(ffo, "FFO") if reit else missing("only used for REITs")

    pays = paid.ok and paid.value > 0
    source, name = (m["ffo"], "FFO") if reit else (fcf, "free cash flow")
    m["dividend_cover"] = (missing(not_for_banks) if bank else
                           div(source, paid, name, "dividends") if pays else
                           missing("no dividend paid" if paid.ok else paid.reason))

    m["eps"] = div(ni, shares, "net income", "shares outstanding")
    m["bvps"] = div(equity, shares, "equity", "shares outstanding")
    price = c.fact("price")
    m["market_cap"] = calc(price.value * shares.value if price.ok and shares.ok else None, "price x shares outstanding",
                           {"price": price, "shares outstanding": shares})

    for key, s, name in (("net_income", get("net_income"), "net income"), ("fcf", get("fcf"), "free cash flow"),
                         ("ebitda", get("ebitda"), "EBITDA"), ("owner_earnings", owner, "owner earnings")):
        m["avg_" + key] = series_average(s, name)

    dps = ratio_series(paid_series(get("dividends")), get("shares"), "dividends", "shares")
    key_inputs = {"revenue": rev, "gross profit": m["gross_profit"], "operating income": op, "net income": ni,
                  "free cash flow": fcf, "EBITDA": ebitda, "debt": debt, "cash": cash, "equity": equity, "shares": shares}
    if bank:
        for k in ("gross profit", "free cash flow", "EBITDA"):
            key_inputs.pop(k)
    return Metrics(period=base, values=m,
                   series={**S, **margins, "roic": roic, "owner_earnings": owner, "ffo": ffo, "dps": dps},
                   is_bank=bank, is_reit=reit, is_commodity=is_commodity(c.sector, c.industry, cfg),
                   is_software=is_software(c.industry, cfg),
                   missing_inputs=[k for k, f in key_inputs.items() if not f.ok],
                   op_income_conflict=conflict, ebit_used=ebit_used)


def _ebit_is_plausible(c: Company, ebit: Figure, revenue: Figure, cfg: dict) -> bool:
    """For financial companies EBIT leaves out interest, their main cost, or counts investment income."""
    s = cfg["sector"]
    return bool(c.industry and c.sector not in s["financial_sectors"] and not is_bank_or_insurer(c.industry, cfg)
                and revenue.ok and revenue.value > 0 and ebit.value / revenue.value <= s["max_ebit_margin"])


def _conflict(op: Figure, ebit: Figure, reported: Figure) -> str:
    """Yahoo derives operating income when a company does not report it, and for some ASX companies
    counts costs twice. A loss there next to a positive EBIT is a warning sign. With a reported
    figure the gap is real, usually interest income."""
    if op.ok and ebit.ok and not reported.ok and op.value < 0 < ebit.value:
        return (f"Yahoo's operating income ({op.value / 1e6:,.0f}m) is negative while its profit before interest and tax "
                f"({ebit.value / 1e6:,.0f}m) is positive.")
    return ""


def _abs(f: Figure) -> Figure:
    """Outflows are reported as negative numbers."""
    return f if not f.ok else f.with_(value=abs(f.value))


def paid_series(s: Series) -> Series:
    return {p: _abs(f) for p, f in s.items()}
