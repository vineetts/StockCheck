"""Valuation methods (§6.4), fair multiples, weights matrix (§6.5) and area weights (§6.9)."""
import pytest

from app.core.methods.multiples import clean_median, fair_multiples
from app.core.overrides import Overrides
from app.core.sector import SectorInfo
from app.core.weights import Adjustment, area_weights, phase_ratings
from app.pipeline import analyse
from tests.fixtures import companies as F


def run(co, o=None, peers=None, cfg=None):
    from app.config import load_config
    return analyse(F.fetched(co, peers), o or Overrides(), cfg or load_config())


def test_clean_median_excludes_negatives_and_outliers():
    assert clean_median([10, 20, -5, 900, None], 150) == 15
    assert clean_median([-1, 200], 150) is None


def test_fair_multiples_sources(cfg):
    peers = [F.peer("A", pe=10), F.peer("B", pe=20), F.peer("C", pe=-3), F.peer("D", pe=400)]
    fm = fair_multiples(peers, cfg, Overrides(fair_multiples={"pb": 1.5}))
    assert fm.figures["pe"].value == 15 and fm.source["pe"] == "peers"
    assert fm.source["pb"] == "user" and fm.figures["pb"].value == 1.5
    none = fair_multiples([], cfg, Overrides())
    assert none.figures["pe"].value == 15.0 and none.source["pe"] == "generic"
    assert none.figures["ps"].value == 3.0 and none.figures["pgp"].value == 6.0
    assert none.figures["ev_ebitda"].value == 10.0 and none.figures["pb"].value == 2.0


def test_matrix_and_estimated_cap(cfg):
    r = phase_ratings(1, SectorInfo(), cfg)
    assert r["tam"][0] == 1 and "capped" in r["tam"][1]
    assert r["ps"][0] == 2 and r["pgp"][0] == 1 and r["dcf"][0] == 0
    assert phase_ratings(4, SectorInfo(), cfg)["dcf"][0] == 3
    assert phase_ratings(5, SectorInfo(), cfg)["book"][0] == 2
    assert phase_ratings(3, SectorInfo(), cfg)["reverse_dcf"][0] is None


def test_weights_normalise_over_methods_with_values(cfg):
    a = run(F.capital_return())
    assert a.method_weights.total == pytest.approx(100)
    # TAM, replacement and sum of parts need agents: no weight
    for k in ("tam", "replacement", "sotp", "reverse_dcf"):
        assert a.method_weights.weight(k) == 0
    # phase 4 ratings: dcf 3 is the largest weight
    w = {k: a.method_weights.weight(k) for k in a.methods}
    assert max(w, key=w.get) == "dcf"


def test_custom_weights(cfg):
    a = run(F.capital_return(), Overrides(method_weights={"dcf": 50, "pe": 50, "tam": 100}))
    assert a.method_weights.mode == "custom"
    assert a.method_weights.weight("dcf") == pytest.approx(50)
    assert a.method_weights.weight("tam") == 0 and "tam" in a.method_weights.note


def test_agent_methods_need_agent():
    a = run(F.hyper_growth())
    for k in ("tam", "replacement", "sotp"):
        assert a.methods[k].status == "needs_agent" and "needs agent" in a.methods[k].value.reason


def test_forward_pe_fallback_is_labelled():
    a = run(F.capital_return())
    assert a.methods["fwd_pe"].value.estimate
    co = F.capital_return()
    co.forward_eps = F.fig(3.0, F.YAHOO, "forwardEps", unit="USD")
    a = run(co, Overrides(fair_multiples={"fwd_pe": 20}))
    assert a.methods["fwd_pe"].value.value == pytest.approx(60.0) and not a.methods["fwd_pe"].value.estimate


def test_bank_rules():
    a = run(F.bank())
    for k in ("dcf", "pfcf", "fwd_pfcf", "p_owner"):
        assert a.method_weights.weight(k) == 0
        assert "banks" in a.methods[k].value.reason
    assert a.methods["roe_pb"].has_value and a.method_weights.weight("roe_pb") > 0
    assert any(c.key == "debt_load" and c.status == "na" for c in a.checks)
    assert a.sector.banner and "limited applicability" in a.sector.banner


def test_reit_book_value_rated():
    a = run(F.reit())
    assert a.method_weights.rows["book"].rating >= 2 and a.method_weights.weight("book") > 0


def test_miner_uses_mid_cycle_and_is_cyclical():
    a = run(F.miner())
    assert a.sector.miner and a.sector.cyclical
    assert "mid-cycle" in a.dcf_inputs.fcf0.prov.formula
    assert "mid-cycle" in a.methods["pe"].note
    assert any(f.name == "Cyclical industry" and f.applied for f in a.mos.factors)


def test_ev_ebitda_floored_at_zero():
    co = F.make_company("LEV", price=1.0, shares=100, rows={
        "revenue": [1000, 900], "operating_income": [50, 45], "net_income": [20, 18], "ebitda": [60, 55],
        "debt": [5000, 5000], "cash": [0, 0]})
    a = run(co)
    assert a.methods["ev_ebitda"].value.value == 0.0 and "floored" in a.methods["ev_ebitda"].note


def test_area_weights_defaults_adjustments_and_override(cfg):
    w = area_weights(2, cfg)
    assert w.final == {"Moat": 25, "Management": 15, "Growth & profits": 45, "Balance sheet": 15}
    adj = [Adjustment("industry", "Balance sheet", 10, "bank"), Adjustment("market", "Balance sheet", 5, "rates"),
           Adjustment("industry", "Moat", 25, "too big")]
    w = area_weights(4, cfg, adj)
    # per-source cap ±10, total cap ±10, then renormalised to 100
    assert sum(w.final.values()) == pytest.approx(100)
    raw = {"Moat": 40, "Management": 30, "Growth & profits": 20, "Balance sheet": 30}
    assert w.final["Moat"] == pytest.approx(raw["Moat"] / 120 * 100)
    o = area_weights(4, cfg, override={"Moat": 50, "Management": 50, "Growth & profits": 0, "Balance sheet": 0})
    assert o.final["Moat"] == 50 and o.default["Moat"] == 30
    assert area_weights(None, cfg) is None


def test_phase_unknown_gives_no_weights():
    a = run(F.short_history())
    assert a.method_weights.mode == "none" and not a.fair_value.ok
    assert not a.business.value.ok
