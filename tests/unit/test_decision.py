import pytest

from app.core.decision import decide, valuation_call, valuation_score
from app.core.overrides import Overrides

U, F, O, N = "Undervalued", "Fairly valued", "Overvalued", "Not available"


@pytest.mark.parametrize("phase, business, call, want", [
    (5, 3.5, U, "Watch"), (5, 3.4, U, "Pass"), (5, 4.5, F, "Pass"), (5, None, U, "Pass"),
    (4, 3.5, U, "Buy"), (4, 2.4, U, "Pass"), (4, 2.4, F, "Pass"), (4, 2.4, N, "Pass"),
    (4, 3.5, O, "Watch"), (4, 3.4, O, "Pass"), (4, 3.0, U, "Watch"), (4, 4.0, F, "Watch"),
    (4, 4.0, N, "Watch"), (4, None, U, "Watch"), (None, 5.0, U, "Watch"), (None, 2.0, U, "Pass"),
])
def test_decision_table(cfg, phase, business, call, want):
    assert decide(blocked=[], phase=phase, business=business, call=call, min_business=3.5, cfg=cfg).label == want


def test_value_trap_is_named(cfg):
    assert "value trap" in decide(blocked=[], phase=3, business=2, call=U, min_business=3.5, cfg=cfg).reason


def test_block_beats_everything(cfg):
    d = decide(blocked=["Price: missing"], phase=4, business=5, call=U, min_business=3.5, cfg=cfg)
    assert d.label == "Blocked" and d.detail == ["Price: missing"]


@pytest.mark.parametrize("gap, call", [(0.15, U), (0.149, F), (-0.149, F), (-0.15, O), (None, N)])
def test_valuation_call(gap, call):
    assert valuation_call(gap, 0.15) == call


def test_valuation_score(cfg):
    got = [valuation_score(g, cfg) for g in (-0.9, -0.4, 0, 0.4, 0.9)]
    assert got == [0, 0, pytest.approx(2.5), 5, 5] and valuation_score(None, cfg) is None


def steps(a):
    return {name.split(" (")[0].split(":")[0]: x for name, x in a.mos.steps}


@pytest.mark.parametrize("symbol, required", [
    ("STRT", 0.25), ("LEVR", 0.15), ("MINE.AX", 0.25), ("MATR", 0.10), ("GAPS", 0.20), ("NEWB", 0.20)])
def test_margin_of_safety(run, symbol, required):
    assert run(symbol).mos.required == pytest.approx(required)


def test_mos_reasons(run):
    assert steps(run("STRT")) == {"Starting point": 0.15, "Early lifecycle phase": 0.10}
    assert "Cyclical industry" in steps(run("MINE.AX")) and "Thin data" in steps(run("GAPS"))
    assert steps(run("REIT"))["Net debt 6.1x EBITDA"] == 0.05


def test_mos_is_clamped(run, cfg):
    cfg["mos"]["base"] = 0.38
    a = run("STRT", cfg=cfg)
    assert a.mos.required == 0.40 and a.mos.clamped


def test_mos_and_min_business_overrides(run):
    assert run("MATR", ov=Overrides(mos=0.9)).decision.label == "Watch"
    assert run("MATR", ov=Overrides(min_business=5.0)).decision.label == "Watch"
    assert run("MATR").decision.label == "Buy"


def test_fragile_flag(run):
    assert run("STRT").fragile is None                                  # the DCF carries no weight
    x = run("MATR")
    assert x.fragile is False
    # With the DCF alone and the margin set just under its gap, small changes flip the call.
    ov = Overrides(method_weights={"dcf": 100})
    ov.mos = run("MATR", ov=ov).gap.value - 0.01
    assert run("MATR", ov=ov).fragile is True


def test_user_phase_cannot_unlock_a_buy_without_history(run):
    ov = Overrides(phase=4, area_scores={"Moat": 5, "Management": 5, "Growth & profits": 5, "Balance sheet": 5},
                   method_weights={"ps": 100}, fair_multiples={"ps": 100})
    a = run("NEWB", ov=ov)
    assert a.call == U and a.decision.label == "Watch"


def test_far_below_high_is_a_reminder_only(run, provider):
    before = run("LEVR").mos.required
    provider.companies["MATR"]["info"]["fiftyTwoWeekHigh"] = 100.0
    a = run("MATR")
    assert a.mos.required == 0.10 <= before and any("52-week high" in n for n in a.notes)
