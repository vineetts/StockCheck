"""Expected return (SPEC §6.6): the discount rate that makes the DCF equal today's price."""
from __future__ import annotations

from dataclasses import dataclass

from app.core.methods import dcf as D
from app.core.methods.catalogue import DcfInputs
from app.data.provenance import Figure, calc, na


@dataclass
class ExpectedReturn:
    value: Figure
    basis: str  # DCF-based | indicative | scenario-based | not available
    excess: Figure  # ER − WACC
    bound: str | None = None


def expected_return(price: Figure, dcf_in: DcfInputs, wacc: Figure, dcf_weighted: bool, cfg: dict) -> ExpectedReturn:
    if not (dcf_in.fcf0.ok and dcf_in.fcf0.value > 0):
        why = ("FCF is not positive; a scenario-based ER needs the hype-check scenarios (Phase 3)"
               if dcf_in.fcf0.ok else f"FCF not available ({dcf_in.fcf0.reason})")
        v = na("expected return", why, unit="pct")
        return ExpectedReturn(v, "not available", na("ER − WACC", why, unit="pts"))
    if not price.ok or not dcf_in.shares.ok:
        v = na("expected return", "price or share count missing", unit="pct")
        return ExpectedReturn(v, "not available", na("ER − WACC", "no expected return", unit="pts"))
    a = dcf_in.args()
    a.pop("discount")
    res = D.implied_discount(price.value, a["fcf0"], a["growth"], a["years"], a["terminal_growth"],
                             a["net_debt"], a["shares"], a["fade"], hi=cfg["valuation"]["er_max"],
                             iterations=cfg["expected_return"]["bisection_iterations"])
    if res is None:
        v = na("expected return", "DCF cannot be solved for this price", unit="pct")
        return ExpectedReturn(v, "not available", na("ER − WACC", "no expected return", unit="pts"))
    basis = "DCF-based" if dcf_weighted else "indicative"
    note = {"high": f"at least {res['rate']:.0%} (search cap)",
            "low": "below terminal growth: the price exceeds any DCF value"}.get(res["bound"])
    v = calc(res["rate"], "expected return", "discount rate r (> terminal growth) where DCF value = price",
             [price, dcf_in.fcf0, dcf_in.growth, dcf_in.terminal_growth, dcf_in.net_debt, dcf_in.shares],
             unit="pct", note=note)
    excess = calc(v.value - wacc.value if wacc.ok else None, "ER − WACC", "expected return − WACC", [v, wacc],
                  unit="pts")
    return ExpectedReturn(v, basis, excess, res["bound"])
