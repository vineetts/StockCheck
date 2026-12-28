"""The valuation method catalogue: fair value per share from each method (SPEC §6.4)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from statistics import mean, median

from app.core.methods.dcf import DcfInputs, dcf, expected_return, reverse_dcf, sensitivity
from app.core.metrics import Metrics
from app.core.overrides import Overrides
from app.data.company import Company
from app.data.provenance import Figure, calc, missing
from app.data.registry import Market

NAMES = {
    "tam": "Total addressable market", "ps": "Price / sales", "pgp": "Price / gross profit",
    "fwd_pe": "Forward P/E", "fwd_pfcf": "Forward P/FCF", "pe": "Trailing P/E", "pfcf": "Trailing P/FCF",
    "dcf": "DCF", "ev_ebitda": "EV/EBITDA", "owner_earnings": "P/Owner earnings", "graham": "Graham number",
    "book": "Book value", "replacement": "Replacement cost", "sum_of_parts": "Sum of parts",
    "roe_book": "ROE-based book value",
}
MULTIPLE_NAMES = {"pe": "P/E", "fwd_pe": "Forward P/E", "pfcf": "P/FCF", "fwd_pfcf": "Forward P/FCF",
                  "ev_ebitda": "EV/EBITDA", "ps": "P/S", "pgp": "P/GP", "pb": "P/B"}


@dataclass
class Valuation:
    values: dict[str, Figure]                       # method -> fair value per share
    multiples: dict[str, Figure]                    # fair multiples used
    dcf_inputs: DcfInputs | None = None
    dcf_detail: dict | None = None
    dcf_reason: str = ""
    growth: Figure = field(default_factory=lambda: missing("not calculated"))
    fcf0: Figure = field(default_factory=lambda: missing("not calculated"))
    reverse: Figure = field(default_factory=lambda: missing("not calculated"))
    expected_return: Figure = field(default_factory=lambda: missing("not calculated"))
    excess_return: Figure = field(default_factory=lambda: missing("not calculated"))
    grid: list = field(default_factory=list)


def clean_median(values, cap: float) -> float | None:
    """Median of positive values below a sanity cap."""
    kept = [v for v in values if v is not None and 0 < v < cap]
    return median(kept) if kept else None


def fair_multiples(peers: list, ov: Overrides, cfg: dict) -> dict[str, Figure]:
    out = {}
    caps, defaults = cfg["multiple_caps"], cfg["default_multiples"]
    for key, name in MULTIPLE_NAMES.items():
        source_key = "pfcf" if key == "fwd_pfcf" else key       # peers have no forward FCF consensus
        figs = {p.symbol: p.multiples[source_key] for p in peers if source_key in p.multiples}
        mid = clean_median([f.value for f in figs.values()], caps[source_key])
        used = {s: f for s, f in figs.items() if f.ok and 0 < f.value < caps[source_key]}
        if key in ov.fair_multiples:
            out[key] = Figure(ov.fair_multiples[key], source="your override", field=f"fair {name}")
        elif mid is not None:
            out[key] = calc(mid, f"median of {len(used)} peer{'s' if len(used) != 1 else ''}", used)
        else:
            out[key] = Figure(defaults[key], source="config default", field=f"default_multiples.{key}",
                              estimate="generic multiple, no usable peers")
    return out


def _per_share(total: float, shares: Figure) -> float | None:
    return total / shares.value if shares.ok and shares.value > 0 else None


def _multiple(base: Figure, name: str, mult: Figure, mult_name: str, shares: Figure | None = None) -> Figure:
    """base x fair multiple, per share when `shares` is given."""
    inputs = {name: base, f"fair {mult_name}": mult, **({"shares outstanding": shares} if shares else {})}
    formula = f"{name} x fair {mult_name}" + (" / shares outstanding" if shares else "")
    if not base.ok:
        return calc(None, formula, inputs, reason=base.reason)
    if base.value <= 0:
        return calc(None, formula, inputs, reason=f"{name} is zero or negative")
    value = base.value * mult.value
    return calc(_per_share(value, shares) if shares else value, formula, inputs)


def tam_value(tam: float, share: float, margin: float, pe: float, years: int, discount: float, shares: float) -> float:
    """Mature-market earnings at a mature P/E, discounted back, per share."""
    return tam * share * margin * pe / (1 + discount) ** years / shares


def graham(eps: Figure, bvps: Figure, constant: float) -> Figure:
    ok = eps.ok and bvps.ok and eps.value > 0 and bvps.value > 0
    return calc(math.sqrt(constant * eps.value * bvps.value) if ok else None,
                f"square root of ({constant} x EPS x book value per share)", {"EPS": eps, "book value per share": bvps},
                reason="" if ok or not (eps.ok and bvps.ok) else "EPS or book value is zero or negative")


def floor_zero(fig: Figure) -> Figure:
    """Debt larger than the business value leaves shareholders with nothing, not less than nothing."""
    return fig if not fig.ok or fig.value >= 0 else fig.with_(value=0.0, formula=fig.formula + ", floored at zero")


def _starting_fcf(m: Metrics, ov: Overrides) -> Figure:
    mode = ov.fcf_base
    if mode == "auto":
        mode = "average" if m.is_commodity else "latest"
    if mode == "average":
        return m["avg_fcf"]
    if mode == "avg3":
        recent = dict(list(m.series["fcf"].items())[:3])
        return (calc(mean(f.value for f in recent.values()), f"average free cash flow over {len(recent)} years",
                     {f"free cash flow {p}": f for p, f in recent.items()}) if recent else m["fcf"])
    return m["fcf"]


def _growth(m: Metrics, ov: Overrides, cfg: dict) -> Figure:
    vc = cfg["valuation"]
    if ov.growth is not None:
        return Figure(ov.growth, source="your override", field="early growth")
    past = m["fcf_cagr"]
    if past.ok:
        lo, hi = vc["min_growth"], vc["max_growth"]
        return calc(min(max(past.value, lo), hi), f"past FCF growth, limited to {lo:.0%} to {hi:.0%}",
                    {"past FCF growth": past}, estimate="past growth assumed to continue, then fade")
    return Figure(vc["default_growth"], source="config default", field="valuation.default_growth",
                  estimate="past FCF growth not available")


def value_all(c: Company, m: Metrics, peers: list, rates: dict[str, Figure], market: Market,
              ov: Overrides, cfg: dict) -> Valuation:
    vc = cfg["valuation"]
    shares, price, disc = c.fact("shares"), c.fact("price"), rates["wacc"]
    mult = fair_multiples(peers, ov, cfg)
    growth, fcf0 = _growth(m, ov, cfg), _starting_fcf(m, ov)
    out = Valuation(values={}, multiples=mult, growth=growth, fcf0=fcf0)
    v = out.values

    # Miners and commodity producers: average of available years instead of the latest (§6.5.4)
    cyc = m.is_commodity
    ni = m["avg_net_income"] if cyc else m["net_income"]
    ebitda = m["avg_ebitda"] if cyc else m["ebitda"]
    owner = m["avg_owner_earnings"] if cyc else m["owner_earnings"]
    prefix = "mid-cycle " if cyc else ""
    eps = calc(_per_share(ni.value, shares) if ni.ok else None, f"{prefix}net income / shares outstanding",
               {f"{prefix}net income": ni, "shares outstanding": shares})

    v["ps"] = _multiple(m["revenue"], "revenue", mult["ps"], "P/S", shares)
    v["pgp"] = _multiple(m["gross_profit"], "gross profit", mult["pgp"], "P/GP", shares)
    v["pe"] = _multiple(eps, f"{prefix}EPS", mult["pe"], "P/E")
    v["pfcf"] = _multiple(fcf0 if cyc else m["fcf"], f"{prefix}free cash flow", mult["pfcf"], "P/FCF", shares)

    g = m["growth"]                             # the g of SPEC §6.3
    fwd = c.fact("forward_eps")
    if not fwd.ok:
        fwd = calc(eps.value * (1 + g.value) if eps.ok and g.ok else None, f"{prefix}EPS x (1 + revenue growth)",
                   {f"{prefix}EPS": eps, "revenue growth": g},
                   estimate=f"fallback, because {fwd.reason or 'there is no consensus'}")
    v["fwd_pe"] = _multiple(fwd, "forward EPS", mult["fwd_pe"], "forward P/E")
    fwd_fcf = calc(fcf0.value * (1 + g.value) if fcf0.ok and g.ok else None, "free cash flow x (1 + revenue growth)",
                   {"free cash flow": fcf0, "revenue growth": g}, estimate="no consensus free cash flow, grown from the starting figure")
    v["fwd_pfcf"] = _multiple(fwd_fcf, "forward free cash flow", mult["fwd_pfcf"], "forward P/FCF", shares)

    nd = m["net_debt"]
    ev_in = {f"{prefix}EBITDA": ebitda, "fair EV/EBITDA": mult["ev_ebitda"], "net debt": nd, "shares outstanding": shares}
    ok = ebitda.ok and ebitda.value > 0 and nd.ok
    v["ev_ebitda"] = floor_zero(calc(
        _per_share(ebitda.value * mult["ev_ebitda"].value - nd.value, shares) if ok else None,
        f"({prefix}EBITDA x fair EV/EBITDA - net debt) / shares outstanding", ev_in,
        reason="EBITDA is zero or negative" if ebitda.ok and ebitda.value <= 0 else ""))
    v["owner_earnings"] = _multiple(owner, f"{prefix}owner earnings", mult["pfcf"], "P/FCF", shares)
    v["graham"] = graham(eps, m["bvps"], vc["graham_constant"])
    v["book"] = _multiple(m["bvps"], "book value per share", mult["pb"], "P/B")

    roe, ke = m["roe"], rates["ke"]
    ok = m["bvps"].ok and m["bvps"].value > 0 and roe.ok and roe.value > 0
    v["roe_book"] = (calc(m["bvps"].value * roe.value / ke.value if ok else None,
                          "book value per share x (return on equity / cost of equity)",
                          {"book value per share": m["bvps"], "return on equity": roe, "cost of equity": ke},
                          reason="" if ok or not (m["bvps"].ok and roe.ok) else "book value or return on equity is zero or negative")
                     if m.is_bank else missing("only used for banks and insurers"))

    # Inputs that come from agents in Phase 3, or from the user now
    t = ov.tam
    if t and shares.ok:
        v["tam"] = calc(tam_value(t["tam"], t["share"], t["margin"], t["pe"], int(t["years"]), disc.value, shares.value),
                        "market x share x margin x P/E, discounted back, / shares outstanding",
                        {k: Figure(float(t[k]), source="your override", field=k) for k in ("tam", "share", "margin", "pe", "years")}
                        | {"discount rate": disc, "shares outstanding": shares}, estimate="based on your market-size inputs")
    else:
        v["tam"] = missing("needs agent (Phase 3), or enter your own market-size inputs")
    for key, value in (("replacement", ov.replacement_value), ("sum_of_parts", ov.sum_of_parts_value)):
        v[key] = (Figure(value, source="your override", field=NAMES[key]) if value is not None
                  else missing("needs agent (Phase 3), or enter your own value"))

    _dcf(out, m, rates, market, ov, cfg, price, shares)
    return out


def _dcf(out: Valuation, m: Metrics, rates, market: Market, ov: Overrides, cfg, price, shares):
    vc = cfg["valuation"]
    years = ov.years or vc["forecast_years"]
    fade = vc["fade"] if ov.fade is None else ov.fade
    tg = (Figure(ov.terminal_growth, source="your override", field="terminal growth") if ov.terminal_growth is not None
          else Figure(market.tg, source="config default", field=f"markets.{market.key}.tg", estimate="market default"))
    nd, disc = m["net_debt"], rates["wacc"]
    inputs = {"starting free cash flow": out.fcf0, "early growth": out.growth, "terminal growth": tg,
              "discount rate": disc, "net debt": nd, "shares outstanding": shares}
    reason = ""
    if m.is_bank:
        reason = "free cash flow is not meaningful for banks and insurers"
    elif all(f.ok for f in inputs.values()):
        if out.fcf0.value <= 0:
            reason = "free cash flow is zero or negative"
        elif disc.value <= tg.value:
            reason = "the discount rate must be higher than terminal growth"
    else:
        reason = "needs " + ", ".join(n for n, f in inputs.items() if not f.ok)
    if reason:
        out.dcf_reason = reason
        out.values["dcf"] = missing(reason)
        out.reverse = missing(reason)
        er_reason = reason + ("; the scenario-based version comes with the hype check in Phase 3"
                              if out.fcf0.ok and out.fcf0.value <= 0 and not m.is_bank else "")
        out.expected_return = missing(er_reason)
        out.excess_return = missing(er_reason)
        return

    x = DcfInputs(out.fcf0.value, out.growth.value, years, tg.value, disc.value, nd.value, shares.value, fade)
    out.dcf_inputs, out.dcf_detail = x, dcf(**x.__dict__)
    text = f"{years}-year two-stage DCF" + (", growth fading to terminal" if fade else "")
    out.values["dcf"] = floor_zero(calc(out.dcf_detail["per_share"], text, inputs))
    out.grid = [[(r, g, None if val is None else max(val, 0.0)) for r, g, val in row]
                for row in sensitivity(x, vc["grid_discount"], vc["grid_terminal"], vc["min_grid_spread"])]
    if not price.ok:
        out.reverse = out.expected_return = out.excess_return = missing("needs price")
        return
    g, bound = reverse_dcf(x, price.value, vc["reverse_low"], vc["reverse_high"])
    limit = {"low": "at or below the search limit", "high": "at or above the search limit"}
    out.reverse = calc(g, "early growth that makes the DCF equal today's price", {**inputs, "price": price},
                       estimate=limit.get(bound, ""))
    r, bound = expected_return(x, price.value, vc["er_high"])
    out.expected_return = calc(r, "discount rate that makes the DCF equal today's price", {**inputs, "price": price},
                               estimate=limit.get(bound, ""))
    out.excess_return = calc(r - disc.value, "expected return - discount rate",
                             {"expected return": out.expected_return, "discount rate": disc})
