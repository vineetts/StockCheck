"""Discount rate (SPEC §6.4 WACC)."""
from __future__ import annotations

from dataclasses import dataclass

from app.core.overrides import Overrides
from app.data.company import CompanyData
from app.data.provenance import Figure, calc, configured, user
from app.data.registry import Market


def capm(rf: float, beta: float, erp: float) -> float:
    """Cost of equity = risk-free rate + beta × equity risk premium."""
    return rf + beta * erp


def wacc(ke: float, kd: float, tax: float, equity_value: float | None, debt: float | None) -> float:
    """Weighted average cost of capital at market value of equity and book debt."""
    if equity_value is None or debt is None or debt <= 0 or equity_value <= 0:
        return ke
    total = equity_value + debt
    return equity_value / total * ke + debt / total * kd * (1 - tax)


@dataclass
class Discount:
    rf: Figure
    erp: Figure
    beta: Figure
    kd: Figure
    tax: Figure
    ke: Figure
    wacc: Figure
    rate: Figure  # what the DCF uses: WACC unless overridden
    terminal_growth: Figure


def build_discount(co: CompanyData, market: Market, debt: Figure, cfg: dict, o: Overrides) -> Discount:
    vc = cfg["valuation"]
    rf = user(o.rf, "risk-free rate", "pct") if o.rf is not None else configured(
        market.rf, "risk-free rate", "pct", note=f"{market.name} default: check the current 10-year yield")
    erp = user(o.erp, "equity risk premium", "pct") if o.erp is not None else configured(
        market.erp, "equity risk premium", "pct", note=f"{market.name} default")
    if o.beta is not None:
        beta = user(o.beta, "beta", "x")
    elif co.beta.ok:
        beta = co.beta
    else:
        beta = configured(vc["beta_default"], "beta", "x", note="Yahoo beta not available; default used")
    kd = user(o.cost_of_debt, "pre-tax cost of debt", "pct") if o.cost_of_debt is not None else calc(
        rf.value + vc["cost_of_debt_spread"], "pre-tax cost of debt",
        f"risk-free rate + {vc['cost_of_debt_spread']:.0%}", [rf], unit="pct")
    tax = user(o.tax_rate, "tax rate (WACC)", "pct") if o.tax_rate is not None else configured(
        market.tax_rate, "tax rate (WACC)", "pct", note=f"{market.name} corporate rate")
    ke = calc(capm(rf.value, beta.value, erp.value), "cost of equity", "rf + β × ERP", [rf, beta, erp],
              unit="pct")
    mcap = co.market_cap
    w = wacc(ke.value, kd.value, tax.value, mcap, debt.value if debt.ok else None)
    wf = calc(w, "WACC", "E/(D+E) × ke + D/(D+E) × kd × (1 − tax); equity at market value, debt at book",
              [ke, kd, tax, co.price, co.shares, debt], unit="pct")
    rate = user(o.discount_rate, "discount rate", "pct") if o.discount_rate is not None else wf
    tg = user(o.terminal_growth, "terminal growth", "pct") if o.terminal_growth is not None else configured(
        market.terminal_growth, "terminal growth", "pct", note=f"{market.name} default")
    return Discount(rf, erp, beta, kd, tax, ke, wf, rate, tg)
