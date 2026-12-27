"""Discount rate (SPEC §6.4)."""
from __future__ import annotations

from app.core.metrics import Metrics
from app.data.company import Company
from app.data.provenance import Figure, calc
from app.data.registry import Market


def capm(rf: float, beta: float, erp: float) -> float:
    return rf + beta * erp


def wacc(ke: float, kd: float, tax: float, equity_value: float, debt: float) -> float:
    total = equity_value + debt
    return equity_value / total * ke + debt / total * kd * (1 - tax)


def discount_rate(c: Company, m: Metrics, market: Market, ov, cfg: dict) -> dict[str, Figure]:
    """Every input as a figure, with user overrides applied."""
    vc = cfg["valuation"]

    def assume(value, override, key, note):
        if override is not None:
            return Figure(override, source="your override", field=key)
        return Figure(value, source="config default", field=f"markets.{market.key}.{key}", estimate=note)

    note = "approximate market default, check the current 10-year government bond yield"
    rf = assume(market.rf, ov.rf, "rf", note)
    erp = assume(market.erp, ov.erp, "erp", "approximate market default")
    tax = assume(market.tax, ov.tax, "tax", "statutory company tax rate, approximate")
    beta = c.fact("beta")
    if ov.beta is not None:
        beta = Figure(ov.beta, source="your override", field="beta")
    elif not beta.ok or beta.value <= 0:
        beta = Figure(vc["default_beta"], source="config default", field="valuation.default_beta",
                      estimate="beta not available or not positive, market average used")
    kd = (Figure(ov.kd, source="your override", field="cost of debt") if ov.kd is not None else
          calc(rf.value + vc["kd_spread"], f"risk-free rate + {vc['kd_spread']:.1%}", {"risk-free rate": rf}))
    ke = calc(capm(rf.value, beta.value, erp.value), "risk-free rate + beta x equity risk premium",
              {"risk-free rate": rf, "beta": beta, "equity risk premium": erp})
    cap, debt = m["market_cap"], m["debt"]
    if ov.wacc is not None:
        w = Figure(ov.wacc, source="your override", field="discount rate")
    elif cap.ok and debt.ok:
        w = calc(wacc(ke.value, kd.value, tax.value, cap.value, debt.value),
                 "equity share x cost of equity + debt share x cost of debt x (1 - tax)",
                 {"cost of equity": ke, "cost of debt": kd, "tax rate": tax, "market cap": cap, "debt": debt})
    else:
        w = calc(ke.value, "cost of equity only", {"cost of equity": ke},
                 estimate="debt or market cap is not available, so the cost of equity is used")
    return {"rf": rf, "erp": erp, "beta": beta, "tax": tax, "kd": kd, "ke": ke, "wacc": w}
