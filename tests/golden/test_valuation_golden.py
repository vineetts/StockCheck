"""Hand-calculated cases (SPEC §14.1.2). The working is in the comments; results match to the cent."""
import pytest

from app.core.methods.catalogue import clean_median, graham, tam_value
from app.core.methods.dcf import DcfInputs, dcf, expected_return, reverse_dcf, sensitivity
from app.core.scoring import banded, interpolate
from app.core.wacc import capm, wacc
from app.core.weights import blend, method_weights
from app.data.provenance import Figure

FLAT = DcfInputs(fcf0=100, growth=0.10, years=2, terminal_growth=0.02, discount=0.10, net_debt=75, shares=10, fade=False)
FADE = DcfInputs(**{**FLAT.__dict__, "fade": True})
CENT = pytest.approx


def cents(x):
    return round(x, 2)


def test_dcf_without_fade():
    # Flows 110, 121. Present values 100, 100. Terminal 121 x 1.02 / 0.08 = 1542.75, worth 1275 today.
    # Enterprise value 1475, less 75 net debt = 1400, over 10 shares = 140.00
    r = dcf(**FLAT.__dict__)
    assert cents(r["ev"]) == 1475.00
    assert cents(r["per_share"]) == 140.00
    assert r["terminal_share"] == CENT(1275 / 1475)


def test_dcf_with_fade():
    # Growth 10% then 2%. Flows 110, 112.20. Present values 100, 92.7273.
    # Terminal 112.2 x 1.02 / 0.08 = 1430.55, worth 1182.2727. Total 1375; (1375 - 75) / 10 = 130.00
    r = dcf(**FADE.__dict__)
    assert r["growth_rates"] == [CENT(0.10), CENT(0.02)]
    assert cents(r["per_share"]) == 130.00


def test_net_cash_adds_to_value():
    assert cents(FLAT.value(net_debt=-75)) == 155.00       # (1475 + 75) / 10


@pytest.mark.parametrize("x, price", [(FLAT, 140.0), (FADE, 130.0)])
def test_reverse_dcf_recovers_growth(x, price):
    growth, bound = reverse_dcf(x, price)
    assert growth == CENT(0.10, abs=1e-9) and bound == ""


@pytest.mark.parametrize("x, price", [(FLAT, 140.0), (FADE, 130.0)])
def test_expected_return_recovers_discount_rate(x, price):
    r, bound = expected_return(x, price)
    assert r == CENT(0.10, abs=1e-9) and bound == ""


def test_expected_return_ignores_the_discount_rate():
    a = expected_return(FLAT, 120.0)[0]
    b = expected_return(DcfInputs(**{**FLAT.__dict__, "discount": 0.15}), 120.0)[0]
    assert a == CENT(b)
    assert a > 0.10                                         # cheaper than 140, so a better return


def test_search_limits_are_reported():
    assert reverse_dcf(FLAT, 1e9) == (1.0, "high")
    assert reverse_dcf(FLAT, 0.01) == (-0.5, "low")
    assert expected_return(DcfInputs(**{**FLAT.__dict__, "net_debt": -5000}), 1.0) == (1.0, "high")


def test_discount_must_exceed_terminal_growth():
    with pytest.raises(ValueError):
        FLAT.value(discount=0.02)
    grid = sensitivity(DcfInputs(**{**FLAT.__dict__, "discount": 0.03}), [-0.02, 0.0], [0.0])
    assert grid[0][0][2] is None and grid[1][0][2] is not None


def test_sensitivity_centre_is_the_base_case():
    grid = sensitivity(FLAT, [-0.01, 0, 0.01], [-0.01, 0, 0.01])
    assert cents(grid[1][1][2]) == 140.00
    assert grid[0][1][2] > grid[1][1][2] > grid[2][1][2]    # higher discount, lower value
    assert grid[1][0][2] < grid[1][1][2] < grid[1][2][2]    # higher terminal growth, higher value


def test_graham():
    # sqrt(22.5 x 2 x 20) = sqrt(900) = 30
    assert cents(graham(Figure(2.0), Figure(20.0), 22.5).value) == 30.00
    assert not graham(Figure(-2.0), Figure(20.0), 22.5).ok
    assert not graham(Figure(2.0), Figure(-1.0), 22.5).ok


def test_tam():
    # 10,000 x 5% x 20% x 15 = 1500. Over 1.1^2 = 1239.669. Over 10 shares = 123.97
    assert cents(tam_value(10_000, 0.05, 0.20, 15, 2, 0.10, 10)) == 123.97


def test_wacc():
    # Cost of equity 4% + 1.2 x 5% = 10%. 75% x 10% + 25% x 6% x (1 - 30%) = 8.55%
    ke = capm(0.04, 1.2, 0.05)
    assert ke == CENT(0.10)
    assert wacc(ke, 0.06, 0.30, 750, 250) == CENT(0.0855)


def test_clean_median_drops_negatives_and_outliers():
    assert clean_median([10, 20, 900, -5, None, 0], 150) == 15
    assert clean_median([-1, 900], 150) is None


def test_weights_and_blend():
    # Ratings 3, 2, 1 where the "2" has no value: weights 75% and 25%. 0.75 x 100 + 0.25 x 60 = 90
    values = {"a": Figure(100.0), "b": Figure(None), "c": Figure(60.0)}
    w = method_weights({"a": 3, "b": 2, "c": 1}, values)
    assert w == {"a": 0.75, "b": 0.0, "c": 0.25}
    assert blend(w, {k: f.value for k, f in values.items()}) == 90
    assert blend({"a": 0.0}, {"a": 1.0}) is None


def test_rating_curves(cfg):
    r = cfg["ratings"]
    gm = lambda x: banded(r["gross_margin"], r["gross_margin_floor"], x)
    assert [gm(x) for x in (0.60, 0.59, 0.40, 0.20, 0.19)] == [5, 3.5, 3.5, 2, 1]
    assert [interpolate(r["roic_spread"], x) for x in (0.0, 0.05, 0.10, 0.30)] == [2.5, 4, 5, 5]
    assert interpolate(r["roic_spread"], 0.025) == CENT(3.25)
    assert [interpolate(r["peer_margin"], x) for x in (-0.2, -0.05, 0, 0.05, 0.2)] == [1, 3, 3, 3, 5]
