"""Rules that an independent review found no test would notice breaking."""
import pytest

from app.core.overrides import Overrides

A = pytest.approx


def setrow(provider, symbol, stmt, row, values):
    provider.companies[symbol]["statements"][stmt][row] = {f"{2025 - i}-12-31": v * 1e6 for i, v in enumerate(values)}


def status(a, name):
    return next(c.status for c in a.checks if c.name.startswith(name))


@pytest.mark.parametrize("wacc, want", [(0.14, "pass"), (0.16, "warn"), (0.19, "fail")])
def test_return_on_capital_is_measured_from_the_discount_rate(run, wacc, want):
    assert status(run("MATR", ov=Overrides(wacc=wacc)), "Return on capital") == want     # ROIC is 18%


@pytest.mark.parametrize("oldest, want", [(104, "pass"), (200, "warn"), (320, "fail")])
def test_operating_profit_against_revenue_growth(run, provider, oldest, want):
    setrow(provider, "LEVR", "income", "Operating Income", [300, 215, 150, oldest])      # revenue grows 20% a year
    assert status(run("LEVR", ov=Overrides(phase=3)), "Operating profit") == want


@pytest.mark.parametrize("phase, want", [(4, "warn"), (3, "pass"), (5, "pass")])
def test_mature_companies_get_stricter_share_count_limits(run, provider, phase, want):
    setrow(provider, "MATR", "balance", "Ordinary Shares Number", [100, 99.7, 99.4, 99.1])       # +0.3% a year
    assert status(run("MATR", ov=Overrides(phase=phase)), "Share count") == want


def test_dividend_must_be_covered_every_year(run, provider):
    setrow(provider, "MATR", "cashflow", "Free Cash Flow", [160, 50, 145, 140])
    assert [t[1] for t in run("MATR").dividend.tests][1] is False


def test_moat_score_when_returns_are_below_the_discount_rate(run):
    parts = {p.name: p.score for p in run("MATR", ov=Overrides(wacc=0.30)).areas["Moat"].parts}
    assert parts["Return on capital above discount rate"] == 1


def test_a_loss_year_removes_the_wide_moat_reduction(run, provider):
    setrow(provider, "MATR", "income", "Net Income Common Stockholders", [150, 145, -5, 135])
    assert run("MATR").mos.required == A(0.15)            # 10% without the loss, see test_decision


def test_emerging_market_margin(run, provider):
    provider.companies["LEVR.NS"] = provider.companies["LEVR"]
    assert run("LEVR.NS").mos.required == A(run("LEVR").mos.required + 0.05)


def test_net_debt_without_ebitda_raises_the_margin(run, provider):
    setrow(provider, "STRT", "balance", "Total Debt", [900] * 4)
    assert run("STRT").mos.required == A(0.30)              # 25% without the debt, see test_decision


def test_miner_owner_earnings_are_mid_cycle(run):
    assert run("MINE.AX").valuation.values["owner_earnings"].value == A(418.125e6 / 100e6 * 15)


def test_excess_return(run):
    v = run("MATR")
    assert v.valuation.excess_return.value == A(v.valuation.expected_return.value - v.rates["wacc"].value)


@pytest.mark.parametrize("oldest, want", [(85, 0.15), (400, 0.0)])
def test_early_growth_is_limited(run, provider, oldest, want):
    setrow(provider, "LEVR", "cashflow", "Free Cash Flow", [260, 185, 130, oldest])
    assert run("LEVR").valuation.growth.value == want


@pytest.mark.parametrize("beta", [0.0, -0.4])
def test_unusable_beta_uses_the_default(run, provider, beta):
    provider.companies["MATR"]["info"]["beta"] = beta
    f = run("MATR").rates["beta"]
    assert f.value == 1.0 and f.estimate


def test_forward_fallbacks_use_revenue_growth(run):
    a = run("LEVR")
    g = (1500 / 870) ** (1 / 3) - 1
    assert a.valuation.values["fwd_pe"].value == A(2.25 * (1 + g) * 15)
    assert a.valuation.values["fwd_pfcf"].value == A(2.60 * (1 + g) * 15)
