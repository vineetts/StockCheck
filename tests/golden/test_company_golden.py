"""End-to-end figures for one fixture company, worked by hand from its statements (in millions)."""
import pytest

from app.core.overrides import Overrides

A = pytest.approx


def test_metrics(run):
    m = run("MATR").metrics
    v = m.v
    assert v("revenue_cagr") == A((1080 / 1000) ** (1 / 3) - 1)
    assert v("revenue_yoy") == A(1080 / 1050 - 1)
    assert v("gross_margin") == A(0.50) and v("gross_margin_trend") == A((0.50 - 0.49) / 3)
    assert v("op_margin") == A(0.20) and v("net_margin") == A(150 / 1080) and v("fcf_margin") == A(160 / 1080)
    assert v("op_income_cagr") == A((216 / 195) ** (1 / 3) - 1)
    assert v("tax_rate") == A(0.25)
    assert v("roic") == A(216 * 0.75 / (800 + 200 - 100))           # 162 / 900 = 18%
    assert v("net_debt") == A(100e6) and v("net_debt_ebitda") == A(100 / 260)
    assert v("interest_cover") == A(21.6) and v("sbc_revenue") == A(10 / 1080)
    assert v("share_cagr") == A((100 / 103) ** (1 / 3) - 1)
    assert v("cash_conversion") == A(160 / 150) and v("capital_return_ratio") == A(100 / 200)
    assert v("dividend_cover") == A(160 / 60) and v("current_ratio") == A(2.0)
    assert v("owner_earnings") == A(150e6)                          # maintenance capex = D&A
    assert v("eps") == A(1.50) and v("bvps") == A(8.00) and v("roe") == A(150 / 800)
    assert not m["runway"].ok


def test_method_values(run):
    v = {k: f.value for k, f in run("MATR").valuation.values.items()}
    cents = lambda k: round(v[k], 2)
    assert cents("ps") == 32.40                 # 1080 x 3 / 100
    assert cents("pgp") == 32.40                # 540 x 6 / 100
    assert cents("pe") == 22.50                 # 1.50 x 15
    assert cents("fwd_pe") == 24.00             # consensus 1.60 x 15
    assert cents("pfcf") == 24.00               # 160 x 15 / 100
    assert cents("ev_ebitda") == 25.00          # (260 x 10 - 100) / 100
    assert cents("owner_earnings") == 22.50     # 150 x 15 / 100
    assert cents("book") == 16.00               # 8 x 2
    assert cents("graham") == 16.43             # sqrt(22.5 x 1.5 x 8) = sqrt(270)
    assert v["tam"] is v["replacement"] is v["sum_of_parts"] is v["roe_book"] is None


def test_peer_multiples(run):
    a = run("MATR", ["PEERA", "PEERB"])
    m = {k: round(f.value, 4) for k, f in a.valuation.multiples.items()}
    # PEERA: market cap 2000. PEERB: market cap 3000, negative free cash flow left out.
    # P/B from the balance sheet: 2000 / 800 and 3000 / 800; Yahoo's bookValue field is ignored.
    assert m == {"pe": 17.5, "fwd_pe": 15.5, "pfcf": 20.0, "fwd_pfcf": 20.0, "ev_ebitda": 10.0, "ps": 2.5, "pgp": 5.5, "pb": 3.125}


def test_wacc_and_dcf_inputs(run):
    a = run("MATR")
    # Cost of equity 4.2% + 1 x 5% = 9.2%. Equity 1500, debt 200, cost of debt 6.2%, tax 21%.
    assert a.rates["ke"].value == A(0.092)
    assert a.rates["wacc"].value == A(1500 / 1700 * 0.092 + 200 / 1700 * 0.062 * 0.79)
    x = a.valuation.dcf_inputs
    assert (x.fcf0, x.net_debt, x.shares, x.years, x.terminal_growth) == (A(160e6), A(100e6), A(100e6), 10, 0.025)
    assert x.growth == A((160 / 140) ** (1 / 3) - 1)


def test_miner_uses_mid_cycle_and_fx(run):
    a = run("MINE.AX")
    v = a.valuation.values
    # Net income average (170 + 290 + 490 + 165) / 4 = 278.75 USD m x 1.5 = 418.125 AUD m
    assert v["pe"].value == A(418.125e6 / 100e6 * 15)
    assert v["pfcf"].value == A((180 + 300 + 510 + 190) / 4 * 1.5 / 100 * 15)
    assert v["ev_ebitda"].value == A(((350 + 520 + 790 + 330) / 4 * 10 - 50) * 1.5 / 100)
    assert "1.5" in a.metrics["revenue"].fx and any("Cyclical" in n for n in a.notes)


def test_bank_uses_book_value_methods(run):
    a = run("BANK")
    v = a.valuation.values
    ke = 0.042 + 0.05
    assert v["roe_book"].value == A(25 * (300 / 2500) / ke)
    for off in ("dcf", "pfcf", "fwd_pfcf", "owner_earnings", "ev_ebitda"):
        assert a.weights[off] == 0
    assert a.ratings["roe_book"] == 3 and a.ratings["book"] == 2
    assert any("limited" in n for n in a.notes) and a.areas["Balance sheet"].final is None


def test_reit_uses_ffo(run):
    a = run("REIT")
    assert a.metrics.v("ffo") == A(230e6)                           # 90 + 140
    assert a.metrics.v("dividend_cover") == A(230 / 160)
    assert a.ratings["book"] == 3 and a.weights["dcf"] == 0
    assert a.metrics["ffo"].estimate


def test_business_score_is_the_weighted_average(run):
    ov = Overrides(area_scores={"Moat": 4, "Management": 3, "Growth & profits": 2, "Balance sheet": 1})
    assert run("MATR", ov=ov).business.value == A(4 * 0.3 + 3 * 0.3 + 2 * 0.2 + 1 * 0.2)       # 2.7
