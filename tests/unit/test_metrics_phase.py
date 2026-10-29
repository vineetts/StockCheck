"""Metrics (§6.2) and phase detection (§6.3)."""
import pytest

from app.core.metrics import cagr_values, compute_metrics
from app.core.phase import detect_phase
from app.core.sector import classify
from tests.fixtures import companies as F
from tests.fixtures.companies import make_company


def metrics(co, cfg):
    return compute_metrics(co, cfg, classify(co.sector, co.industry, cfg))


def test_cagr_values():
    assert round(cagr_values([121, 110, 100]), 6) == 0.10
    assert cagr_values([100, -5]) is None
    assert cagr_values([100]) is None


def test_core_metrics_values(cfg):
    m = metrics(F.operating_leverage(), cfg)
    assert round(m.val("rev_cagr"), 6) == 0.20
    assert round(m.val("gross_margin_latest"), 6) == 0.65
    assert round(m.val("op_margin_trend"), 6) == 0.03  # (18% − 9%) / 3 years
    assert round(m.val("tax_rate"), 6) == 0.21
    assert m.val("net_debt") == pytest.approx(-1.0e9)
    assert m["roic"].ok and m["roic"].prov.formula.startswith("operating income")
    # provenance: calculated figures carry their inputs
    assert m["rev_cagr"].inputs and all(i.prov.source.startswith("Yahoo") for i in m["rev_cagr"].inputs)


def test_tax_rate_clamped_and_default(cfg):
    co = make_company(rows={"revenue": [100, 90], "operating_income": [10, 9], "pretax_income": [10, 9],
                            "tax_provision": [8, 7]})
    assert metrics(co, cfg).val("tax_rate") == 0.40
    co = make_company(rows={"revenue": [100, 90], "operating_income": [-10, -9], "pretax_income": [-10, -9],
                            "tax_provision": [1, 1]})
    m = metrics(co, cfg)
    assert m.val("tax_rate") == 0.25 and m["tax_rate"].estimate


def test_negative_start_cagr_is_not_available(cfg):
    co = make_company(rows={"revenue": [100, 90], "fcf": [10, -5]})
    m = metrics(co, cfg)
    assert not m["fcf_cagr"].ok and "negative" in m["fcf_cagr"].reason


def test_missing_values_never_invented(cfg):
    m = metrics(F.missing_fields(), cfg)
    for key in ("gross_margin_latest", "roic", "net_debt_ebitda", "interest_cover", "current_ratio", "sbc_pct_rev"):
        assert not m[key].ok and m[key].reason, key


def test_owner_earnings_default_and_override(cfg):
    co = F.capital_return()
    m = metrics(co, cfg)
    assert m.val("owner_earnings") == pytest.approx(m.val("net_income"))  # maintenance capex ≈ D&A
    m2 = compute_metrics(co, cfg, classify(co.sector, co.industry, cfg), maintenance_capex_override=0.0)
    assert m2.val("owner_earnings") == pytest.approx(m.val("net_income") + m.val("depreciation"))


def test_rule_of_40_and_runway(cfg):
    m = metrics(F.startup(), cfg)
    assert m["runway_years"].ok and m.val("runway_years") == pytest.approx(150e6 / 35e6)
    m = metrics(F.hyper_growth(), cfg)
    assert m.val("rule_of_40") == pytest.approx((0.40 + 0.02) * 100)


@pytest.mark.parametrize("name,expected", [("startup", 1), ("hyper_growth", 2), ("operating_leverage", 3),
                                           ("capital_return", 4), ("decline", 5)])
def test_phase_for_each_fixture(cfg, name, expected):
    assert detect_phase(metrics(F.ALL[name](), cfg), cfg).phase == expected


def test_phase_rules_order(cfg):
    def ph(g, om, crr, om_trend=0.0):
        n = 4
        rev = [100 * (1 + g) ** i for i in range(n)][::-1]
        oi = [r * (om - om_trend * i) for i, r in enumerate(rev)]
        ocf = [abs(r) * 0.2 for r in rev]
        div = [-o * crr for o in ocf]
        co = make_company(rows={"revenue": rev, "operating_income": oi, "ocf": ocf, "dividends": div})
        return detect_phase(metrics(co, cfg), cfg)
    assert ph(-0.05, 0.2, 0.5).phase == 5           # decline checked first
    assert ph(0.15, -0.20, 0.0).phase == 2          # loss-making, fast growth, om ≥ −40%
    assert ph(0.15, -0.60, 0.0).phase == 1          # loss-making, om < −40%
    assert ph(0.05, -0.10, 0.0).phase == 1          # loss-making, slow growth
    assert ph(0.15, 0.20, 0.50).phase == 4          # crr ≥ 40% before growth test
    assert ph(0.15, 0.20, 0.10).phase == 3
    assert ph(0.04, 0.20, 0.10, om_trend=0.02).phase == 3  # margin trend > +1 pt/yr
    assert ph(0.04, 0.20, 0.10).phase == 4          # otherwise


def test_phase_confidence_low_near_boundaries(cfg):
    rev = [100 * 1.105 ** i for i in range(4)][::-1]
    co = make_company(rows={"revenue": rev, "operating_income": [r * 0.2 for r in rev], "ocf": [20] * 4})
    r = detect_phase(metrics(co, cfg), cfg)
    assert r.confidence == "low" and r.near


def test_insufficient_history_and_override(cfg):
    m = metrics(F.short_history(), cfg)
    r = detect_phase(m, cfg)
    assert r.phase is None and r.confidence == "none"
    r = detect_phase(m, cfg, override=4)
    assert r.phase == 4 and r.overridden
    r = detect_phase(metrics(F.capital_return(), cfg), cfg, override=3)
    assert r.detected == 4 and r.phase == 3 and r.overridden
