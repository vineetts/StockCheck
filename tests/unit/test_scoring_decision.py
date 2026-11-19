"""Quality checks (§6.7), area ratings (§6.8), dividend safety, MoS and decision rules (§6.10), ER (§6.6)."""
import pytest

from app.core.decision import ValuationCall, decide, valuation_call
from app.core.overrides import Overrides
from app.core.scoring import grade, interp_score, step_score
from app.data.provenance import calc, na
from app.pipeline import analyse
from tests.fixtures import companies as F


def run(co, o=None, peers=None):
    from app.config import load_config
    return analyse(F.fetched(co, peers), o or Overrides(), load_config())


def checks(a):
    return {c.key: c for c in a.checks}


def test_grade():
    assert grade(5, 3, 1) == "pass" and grade(2, 3, 1) == "warn" and grade(0, 3, 1) == "fail"
    assert grade(0.01, 0.03, 0.06, higher=False) == "pass" and grade(0.07, 0.03, 0.06, higher=False) == "fail"
    assert grade(None, 1, 0) == "na"


def test_phase_specific_checks():
    c = checks(run(F.startup()))
    assert {"rev_growth", "runway", "gm_trend", "share_cagr", "sbc", "debt_load"} <= set(c)
    assert "roic" not in c and c["rev_growth"].status == "fail"  # 5% < 15%
    c = checks(run(F.hyper_growth()))
    assert c["losses_narrowing"].status == "pass" and c["rule_of_40"].status == "pass"
    c = checks(run(F.operating_leverage()))
    assert {"op_leverage", "om_expanding", "fcf_growing", "roic"} <= set(c)
    assert c["om_expanding"].status == "pass"
    c = checks(run(F.capital_return()))
    assert c["rev_still_growing"].status == "pass" and "div_cover" in c
    c = checks(run(F.decline()))
    assert {"current_ratio", "cash_returned"} <= set(c)


def test_share_count_thresholds_by_phase():
    # +1.3%/yr dilution: pass in phase 1-2 (≤3%), warn in phase 3 (≤2%), fail in phase 4 (>1%)
    co = F.operating_leverage()
    co.statements["shares"] = F.series("shares", [104e6, 103e6, 101.5e6, 100e6], "shares")
    a3 = run(co)
    assert checks(a3)["share_cagr"].status == "warn"
    a4 = run(co, Overrides(phase=4))
    assert checks(a4)["share_cagr"].status == "fail"
    a2 = run(co, Overrides(phase=2))
    assert checks(a2)["share_cagr"].status == "pass"


def test_debt_load_rules():
    c = checks(run(F.operating_leverage()))
    assert c["debt_load"].status == "pass" and c["debt_load"].value_text == "net cash"
    co = F.make_company("NDBT", rows={"revenue": [100, 90], "operating_income": [-5, -4], "net_income": [-5, -4],
                                      "ebitda": [-1, -1], "debt": [100, 100], "cash": [10, 10]})
    assert checks(run(co))["debt_load"].status == "fail"  # net debt with EBITDA ≤ 0


def test_moat_subscores():
    a = run(F.operating_leverage(), peers=[F.peer("P1", gm=0.50), F.peer("P2", gm=0.50)])
    subs = {s.name: s.score for s in a.areas["Moat"].subs}
    assert subs["Gross margin level"] == 5.0           # 65% ≥ 60%
    assert subs["Gross-margin trend check"] == 5.0     # flat -> pass
    assert subs["Gross margin vs peer median"] == 5.0  # +15 pts ≥ +10
    a = run(F.operating_leverage(), peers=[F.peer("P1", gm=0.725)])
    subs = {s.name: s.score for s in a.areas["Moat"].subs}
    assert subs["Gross margin vs peer median"] == pytest.approx(2.0)  # −7.5 pts: halfway between 1 and 3


def test_step_and_interp_scores(cfg):
    t = cfg["areas"]["insider"]
    assert step_score(0.12, t) == 5 and step_score(0.07, t) == 4 and step_score(0.02, t) == 3
    assert step_score(0.001, t) == 2 and step_score(None, t) is None
    anchors = cfg["areas"]["gm_vs_peer_anchors"]
    assert interp_score(0.0, anchors) == 3 and interp_score(0.2, anchors) == 5 and interp_score(-0.2, anchors) == 1


def test_area_override_and_business_breakdown():
    a = run(F.capital_return(), Overrides(area_scores={"Moat": 1.0}))
    assert a.areas["Moat"].overridden and a.areas["Moat"].final == 1.0
    parts = {p[0]: p for p in a.business.parts}
    expected = sum(a.areas[ar].final * w for ar, (_, _, w) in parts.items()) / 100
    assert a.business.value.value == pytest.approx(expected)


def test_dividend_safety():
    a = run(F.capital_return())
    ds = a.dividend_safety
    assert ds is not None and ds.available == 5
    names = {n: ok for n, ok, _ in ds.items}
    assert names["No annual net loss"] is True and names["No dividend cut"] is True
    assert run(F.operating_leverage()).dividend_safety is None
    co = F.capital_return()
    co.statements["dividends"] = F.series("dividends", [-1e9, -2e9, -2e9, -2e9])
    names = {n: ok for n, ok, _ in run(co).dividend_safety.items}
    assert names["No dividend cut"] is False


def test_mos_factors_and_clamp(cfg):
    a = run(F.hyper_growth())
    f = {x.name: x for x in a.mos.factors}
    assert f["Phase 1 or 2"].applied
    assert a.mos.value == pytest.approx(min(max(a.mos.raw, 0.10), 0.40))
    a = run(F.miner())
    f = {x.name: x for x in a.mos.factors}
    assert f["Cyclical industry"].applied
    a = run(F.short_history())
    assert {x.name: x for x in a.mos.factors}["Thin data"].applied
    # red flags need the report agent: listed, not applied
    assert not {x.name: x for x in a.mos.factors}["Report red flags"].applied


def test_emerging_market_mos():
    co = F.capital_return()
    co.symbol, co.market_key = "CAPR.NS", "IN-NSE"
    a = run(co)
    assert {x.name: x for x in a.mos.factors}["Emerging market listing"].applied


def test_sentiment_only_raises_the_bar():
    def cheap():
        co = F.capital_return()
        co.price = F.fig(30.0, F.YAHOO, "price", unit="USD")
        return co
    co = cheap()
    co.high_52w = F.fig(co.price.value * 2, F.YAHOO, "52w high", unit="USD")  # price 50% below high
    a = run(co)
    base = run(cheap())
    assert not base.hype.triggered
    assert a.mos.value == base.mos.value
    assert any("below its 52-week high" in n for n in a.notes)
    co = cheap()
    co.high_52w = F.fig(co.price.value * 1.02, F.YAHOO, "52w high", unit="USD")
    co.return_6m = F.fig(0.45, F.YAHOO, "6m", unit="pct")
    a = run(co)
    assert a.hype.triggered and a.mos.value == pytest.approx(min(base.mos.value + 0.05, 0.40))


def _call(label, gap=0.0):
    return ValuationCall(label, calc(gap, "gap", "x", unit="pct"), calc(2.5, "s", "x"))


@pytest.mark.parametrize("phase,biz,label,expected", [
    (3, 4.0, "Undervalued", "Buy"),
    (3, 2.0, "Undervalued", "Pass"),
    (3, 2.0, "Fairly valued", "Pass"),
    (3, 4.0, "Overvalued", "Watch"),
    (3, 3.0, "Overvalued", "Pass"),
    (3, 3.0, "Undervalued", "Watch"),
    (3, 3.0, "Fairly valued", "Watch"),
    (5, 4.0, "Undervalued", "Watch"),
    (5, 4.0, "Fairly valued", "Pass"),
    (5, 2.0, "Undervalued", "Pass"),
])
def test_decision_table(cfg, phase, biz, label, expected):
    d = decide([], False, phase, calc(biz, "b", "x"), _call(label), cfg)
    assert d.decision == expected


def test_decision_blocked_and_insufficient_history(cfg):
    assert decide(["No price"], False, 3, calc(4.0, "b", "x"), _call("Undervalued"), cfg).decision == "Blocked"
    d = decide([], True, 3, calc(4.0, "b", "x"), _call("Undervalued"), cfg)
    assert d.decision == "Watch" and "Insufficient history" in d.reason
    d = decide([], False, 3, calc(3.2, "b", "x"), _call("Undervalued"), cfg, min_business=3.0)
    assert d.decision == "Buy"
    d = decide([], False, None, na("b", "phase unknown"), _call("Not enough data"), cfg)
    assert d.decision == "Watch"


def test_valuation_call_and_score(cfg):
    c = valuation_call(calc(120, "f", "x"), calc(100, "p", "x"), 0.15, cfg)
    assert c.label == "Undervalued" and c.gap.value == pytest.approx(0.2)
    assert c.score.value == pytest.approx((0.2 + 0.4) / 0.8 * 5)
    assert valuation_call(calc(90, "f", "x"), calc(100, "p", "x"), 0.15, cfg).label == "Fairly valued"
    assert valuation_call(calc(50, "f", "x"), calc(100, "p", "x"), 0.15, cfg).score.value == 0
    assert valuation_call(na("f", "none"), calc(100, "p", "x"), 0.15, cfg).label == "Not enough data"


def test_buy_case_and_fragile_flag():
    co = F.capital_return()
    co.price = F.fig(20.0, F.YAHOO, "price", unit="USD")
    a = run(co)
    assert a.decision.decision == "Buy", (a.business.value.value, a.call.label)
    # a price near fair × (1 − MoS) flips in the DCF grid
    fair = a.fair_value.value
    co.price = F.fig(fair / (1 + a.mos.value) * 0.995, F.YAHOO, "price", unit="USD")
    a2 = run(co)
    assert a2.decision.fragile and "flips" in a2.decision.fragile_detail


def test_expected_return_labels():
    a = run(F.capital_return())
    assert a.expected_return.basis == "DCF-based" and a.expected_return.value.ok
    assert a.expected_return.excess.value == pytest.approx(a.expected_return.value.value - a.discount.wacc.value)
    a = run(F.hyper_growth())
    assert a.expected_return.basis == "indicative"
    a = run(F.startup())
    assert a.expected_return.basis == "not available" and "scenario" in a.expected_return.value.reason
