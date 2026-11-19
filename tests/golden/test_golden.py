"""Golden tests (SPEC §14.1.2): hand-calculated values that must match to the cent.

Worked examples are in the comments so each expected value can be checked with a calculator.
"""
import pytest

from app.core.methods import dcf as D
from app.core.wacc import capm, wacc


def cents(x):
    return round(x, 2)


def test_dcf_no_fade():
    # FCF0 100, g 10% for 3 years, no fade, r 10%, tg 2%, net debt 50, 10 shares
    # flows 110, 121, 133.1 -> PV 100 + 100 + 100 = 300
    # TV = 133.1 × 1.02 / 0.08 = 1697.025 -> PV = 1697.025 / 1.331 = 1275
    # EV 1575, equity 1525, per share 152.50
    r = D.dcf(100, 0.10, 3, 0.02, 0.10, 50, 10, fade=False)
    assert cents(r["ev"]) == 1575.00
    assert cents(r["pv_terminal"]) == 1275.00
    assert cents(r["per_share"]) == 152.50


def test_dcf_with_fade():
    # growth fades linearly 10% -> 6% -> 2%: flows 110, 116.6, 118.932
    # PV: 100 + 96.363636 + 89.355372 = 285.719008
    # TV = 118.932 × 1.02 / 0.08 = 1516.383 -> PV 1139.280992
    # EV 1425.000000 -> equity 1375 -> 137.50 per share
    r = D.dcf(100, 0.10, 3, 0.02, 0.10, 50, 10, fade=True)
    assert [round(g, 4) for g in r["growth_rates"]] == [0.10, 0.06, 0.02]
    assert cents(r["ev"]) == 1425.00
    assert cents(r["per_share"]) == 137.50


def test_reverse_dcf_recovers_growth():
    # Price 152.50 is exactly the no-fade DCF at 10% growth, so the implied growth is 10.00%
    r = D.reverse_dcf(152.50, 100, 3, 0.02, 0.10, 50, 10, fade=False)
    assert r["bound"] is None
    assert round(r["growth"], 4) == 0.1000


def test_reverse_dcf_bounds():
    assert D.reverse_dcf(1.0, 100, 3, 0.02, 0.10, 50, 10)["bound"] == "low"
    assert D.reverse_dcf(1e9, 100, 3, 0.02, 0.10, 50, 10)["bound"] == "high"
    assert D.reverse_dcf(100, -5, 3, 0.02, 0.10, 50, 10) is None


def test_expected_return_recovers_discount():
    # Same DCF at price 152.50 -> the discount rate that equates DCF and price is 10.00%
    r = D.implied_discount(152.50, 100, 0.10, 3, 0.02, 50, 10, fade=False)
    assert r["bound"] is None
    assert round(r["rate"], 4) == 0.1000


def test_graham_number():
    # √(22.5 × 4 × 25) = √2250 = 47.4342 -> 47.43
    import math
    assert cents(math.sqrt(22.5 * 4 * 25)) == 47.43
    from tests.fixtures.companies import make_company
    from app.core.metrics import compute_metrics
    from app.core.sector import classify
    from app.config import load_config
    cfg = load_config()
    # EPS 4 (NI 400 / 100 shares), BVPS 25 (equity 2500)
    co = make_company("GOLD", price=40.0, shares=100, rows={"revenue": [1000, 900], "net_income": [400, 380],
                                                            "operating_income": [500, 450], "equity": [2500, 2400]})
    m = compute_metrics(co, cfg, classify("", "", cfg))
    assert m.val("eps") == 4.0 and m.val("bvps") == 25.0


def test_ev_ebitda_value():
    # (EBITDA 500 × 8 − net debt 1000) ÷ 100 shares = 30.00
    from tests.fixtures.companies import make_company, fetched
    from app.core.overrides import Overrides
    from app.pipeline import analyse
    from app.config import load_config
    co = make_company("EVEB", price=25.0, shares=100, rows={
        "revenue": [5000, 4800], "operating_income": [400, 380], "net_income": [300, 290],
        "ebitda": [500, 480], "debt": [1200, 1200], "cash": [200, 200], "equity": [2000, 1900]})
    a = analyse(fetched(co), Overrides(fair_multiples={"ev_ebitda": 8.0}), load_config())
    assert cents(a.methods["ev_ebitda"].value.value) == 30.00


def test_multiples_values():
    # P/S: revenue/share 50 × 3 = 150.00; P/E: EPS 4 × 15 = 60.00; P/B: BVPS 25 × 2 = 50.00
    from tests.fixtures.companies import make_company, fetched
    from app.core.overrides import Overrides
    from app.pipeline import analyse
    from app.config import load_config
    co = make_company("MULT", price=50.0, shares=100, rows={
        "revenue": [5000, 4800], "gross_profit": [2500, 2400], "operating_income": [600, 550],
        "net_income": [400, 380], "equity": [2500, 2400]})
    a = analyse(fetched(co), Overrides(fair_multiples={"ps": 3.0, "pe": 15.0, "pb": 2.0, "pgp": 4.0}), load_config())
    assert cents(a.methods["ps"].value.value) == 150.00
    assert cents(a.methods["pe"].value.value) == 60.00
    assert cents(a.methods["book"].value.value) == 50.00
    assert cents(a.methods["pgp"].value.value) == 100.00  # GP/share 25 × 4


def test_capm_and_wacc():
    # ke = 4% + 1.2 × 5% = 10%; WACC = 0.75 × 10% + 0.25 × 6% × (1 − 0.3) = 8.55%
    ke = capm(0.04, 1.2, 0.05)
    assert round(ke, 6) == 0.10
    assert round(wacc(ke, 0.06, 0.30, 750, 250), 6) == 0.0855
    assert wacc(ke, 0.06, 0.30, 750, 0) == ke  # no debt -> cost of equity


def test_sensitivity_grid_centre_matches_dcf():
    g = D.sensitivity(100, 0.10, 3, 0.02, 0.10, 50, 10, fade=False)
    assert cents(g[0.10][0.02]) == 152.50
    assert len(g) == 5 and all(len(row) == 5 for row in g.values())


def test_dcf_rejects_discount_below_terminal():
    with pytest.raises(ValueError):
        D.dcf(100, 0.1, 3, 0.05, 0.04, 0, 10)
