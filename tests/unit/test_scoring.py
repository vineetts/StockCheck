import pytest

from app.core.overrides import Overrides
from app.core.scoring import grade
from app.core.weights import AREAS


@pytest.mark.parametrize("x, higher, limits, want", [
    (8, True, [8, 3], "pass"), (7.9, True, [8, 3], "warn"), (3, True, [8, 3], "warn"), (2.9, True, [8, 3], "fail"),
    (2, False, [2, 3.5], "pass"), (3.5, False, [2, 3.5], "warn"), (3.6, False, [2, 3.5], "fail"), (None, True, [1, 0], "na"),
])
def test_grade(x, higher, limits, want):
    assert grade(x, limits, higher) == want


def names(a, area=None):
    return {c.name: c.status for c in a.checks if area in (None, c.area)}


EXPECTED = {     # SPEC §6.7: which checks apply in which phase
    "STRT": {"Gross margin holding up", "Share count growth", "Stock-based pay vs revenue", "Revenue growth", "Cash runway",
             "Debt load (net debt / EBITDA)"},
    "HYPR": {"Gross margin holding up", "Share count growth", "Stock-based pay vs revenue", "Revenue growth", "Losses narrowing",
             "Rule of 40", "Debt load (net debt / EBITDA)"},
    "LEVR": {"Gross margin holding up", "Share count growth", "Stock-based pay vs revenue", "Return on capital vs discount rate",
             "Operating profit outgrowing revenue", "Operating margin expanding", "Free cash flow growing",
             "Profits backed by cash", "Debt load (net debt / EBITDA)", "Interest cover"},
    "MATR": {"Gross margin holding up", "Share count growth", "Stock-based pay vs revenue", "Return on capital vs discount rate",
             "Revenue still growing", "Dividend covered by free cash flow", "Profits backed by cash",
             "Debt load (net debt / EBITDA)", "Interest cover"},
    "DECL": {"Gross margin holding up", "Share count growth", "Stock-based pay vs revenue", "Return on capital vs discount rate",
             "Returning cash, not defending", "Profits backed by cash", "Debt load (net debt / EBITDA)", "Interest cover",
             "Short-term liquidity (current ratio)"},
}


@pytest.mark.parametrize("symbol", EXPECTED)
def test_checks_by_phase(run, symbol):
    assert set(names(run(symbol))) == EXPECTED[symbol]


def test_net_debt_without_ebitda_fails(run, provider):
    s = provider.companies["STRT"]["statements"]["balance"]
    s["Total Debt"] = {p: 900e6 for p in s["Total Debt"]}
    assert names(run("STRT"))["Debt load (net debt / EBITDA)"] == "fail"


def test_missing_checks_are_left_out_of_the_score(run):
    a = run("MINE.AX")
    assert names(a)["Stock-based pay vs revenue"] == "na"
    parts = [p.score for p in a.areas["Management"].parts if p.score is not None]
    assert a.areas["Management"].final == pytest.approx(sum(parts) / len(parts))


def test_insider_ownership_counts_in_management(run):
    parts = {p.name: p.score for p in run("MATR").areas["Management"].parts}
    assert parts["Insider ownership"] == 4                  # 6% is in the 5-10% band


def test_peers_add_the_margin_comparison(run):
    part = lambda a: {p.name: p.score for p in a.areas["Moat"].parts}["Gross margin vs peers"]
    assert part(run("MATR")) is None
    assert part(run("MATR", ["PEERA", "PEERB"])) == pytest.approx(3)      # 50% vs 45% median: +5 pts


def test_override_keeps_the_suggestion_visible(run):
    x = run("MATR", ov=Overrides(area_scores={"Moat": 1.0})).areas["Moat"]
    assert x.overridden and x.final == 1.0 and x.suggested > 3


def test_area_weights(run):
    a = run("MATR", ov=Overrides(area_weights={"Moat": 50, "Management": 50}))
    assert a.area_weights == {"Moat": 0.5, "Management": 0.5, "Growth & profits": 0, "Balance sheet": 0}
    assert a.default_area_weights == dict(zip(AREAS, (0.3, 0.3, 0.2, 0.2)))


def test_config_weights_sum_to_100(cfg):
    assert all(sum(w) == 100 for w in cfg["area_weights"].values())


def test_dividend_safety(run):
    assert run("MATR").dividend.score == 5
    reit = run("REIT").dividend                             # payout 70% of FFO and 6x debt both miss
    assert reit.score == 3 and reit.assessed == 5
    miner = run("MINE.AX").dividend
    assert [t[1] for t in miner.tests][-1] is False         # the dividend was cut
    assert run("BANK").dividend.score is None               # too few tests apply
    assert run("LEVR").dividend.reason == "no dividend paid"
