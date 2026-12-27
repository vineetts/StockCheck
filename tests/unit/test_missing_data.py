"""Missing data is shown as missing, never filled in (SPEC §12, §14.1.3)."""
import json

import pytest

from app.core.analysis import analyse
from app.core.overrides import Overrides
from app.data.company import Company
from tests.fixtures.companies import COMPANIES, NOW


@pytest.mark.parametrize("symbol", COMPANIES)
def test_every_fixture_runs_and_survives_storage(run, symbol):
    a = run(symbol, ["PEERA", "PEERB"])
    c = a.company
    copy = Company.from_dict(json.loads(json.dumps(c.to_dict())))
    assert copy == c
    assert analyse(copy, a.peers, today=NOW.date()).decision == a.decision


@pytest.mark.parametrize("symbol", COMPANIES)
def test_missing_figures_have_reasons_and_present_ones_have_sources(run, symbol):
    a = run(symbol)
    figs = [*a.metrics.values.values(), *a.valuation.values.values(), *a.company.facts.values(), *a.rates.values(),
            *a.valuation.multiples.values(), a.fair, a.gap, a.business, a.valuation.expected_return, a.valuation.reverse,
            *(f for s in a.company.series.values() for f in s.values())]

    def check(f):
        if f.ok:
            assert f.source or f.formula, f
        else:
            assert f.reason, f
        for _, x in f.inputs:
            check(x)
    for f in figs:
        check(f)


def test_sparse_company_invents_nothing(run):
    a = run("GAPS")
    m = a.metrics
    for key in ("gross_margin", "op_margin", "fcf", "net_debt", "net_debt_ebitda", "eps", "roic", "dividends", "capital_return_ratio"):
        assert m[key].value is None, key
    assert not a.fair.ok and a.decision.label == "Watch" and a.confidence == "Medium"
    assert a.rates["beta"].value == 1.0 and a.rates["beta"].estimate


def test_latest_values_never_mix_years(run, provider):
    """An old dividend must not stand in for a year with none reported."""
    row = provider.companies["MATR"]["statements"]["cashflow"]["Operating Cash Flow"]
    del row["2025-12-31"]
    a = run("MATR")
    assert not a.metrics["ocf"].ok and "2025-12-31" in a.metrics["ocf"].reason
    assert not a.metrics["capital_return_ratio"].ok


def test_unreported_zero_is_labelled(run):
    f = run("HYPR").metrics["dividends"]
    assert f.value == 0 and "taken as zero" in f.estimate


def test_debt_is_not_assumed_zero_when_interest_is_paid(run, provider):
    del provider.companies["MATR"]["statements"]["balance"]["Total Debt"]
    assert not run("MATR").metrics["net_debt"].ok


def test_negative_equity_value_is_floored_not_dropped(run):
    a = run("REIT", ov=Overrides(fair_multiples={"ev_ebitda": 3}))
    f = a.valuation.values["ev_ebitda"]
    assert f.value == 0 and "floored" in f.formula and a.weights["ev_ebitda"] > 0


def test_agent_methods_say_so_and_accept_user_inputs(run):
    v = run("DECL").valuation.values
    assert all("needs agent" in v[k].reason for k in ("tam", "replacement", "sum_of_parts"))
    ov = Overrides(replacement_value=9.0, tam=dict(tam=1e10, share=0.05, margin=0.2, pe=15, years=2), wacc=0.10)
    a = run("DECL", ov=ov)
    assert a.weights["replacement"] == pytest.approx(1 / 5)          # book 2, Graham 2, replacement 1
    assert a.valuation.values["tam"].value == pytest.approx(1.5e9 / 1.21 / 1e8)


def test_forward_fallback_is_labelled(run):
    f = dict(run("LEVR").valuation.values["fwd_pe"].inputs)["forward EPS"]
    assert "fallback" in f.estimate


def test_blocked_companies(run):
    for symbol, word in (("NOPX", "Price"), ("NOSH", "Shares")):
        a = run(symbol)
        assert a.decision.label == "Blocked" and word in a.decision.detail[0] and a.confidence == "Blocked"
