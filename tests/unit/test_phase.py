import pytest

from app.core.overrides import Overrides
from app.core.phase import classify


@pytest.mark.parametrize("g, om, crr, trend, phase", [
    (-0.021, 0.20, 0.90, 0.0, 5),       # decline comes before returning capital
    (-0.021, -0.40, 0.0, 0.0, 5),
    (-0.021, -0.41, 0.0, 0.0, 1),       # unless losses are too deep for an established business
    (-0.02, 0.20, 0.90, 0.0, 4),
    (0.10, -0.05, 0.0, 0.0, 2),
    (0.50, -0.40, 0.0, 0.0, 2),
    (0.50, -0.41, 0.0, 0.0, 1),         # losses too deep
    (0.099, -0.05, 0.0, 0.0, 1),        # growth too slow
    (0.10, 0.20, 0.90, 0.0, 3),         # fast growth beats returning capital
    (0.099, 0.20, 0.40, 0.05, 4),       # which beats widening margins
    (0.10, 0.20, 0.39, 0.0, 3),
    (0.04, 0.20, 0.10, 0.011, 3),       # widening margins
    (0.04, 0.20, 0.10, 0.01, 4),
    (0.04, 0.20, None, None, 4),
])
def test_rules(cfg, g, om, crr, trend, phase):
    assert classify(g, om, crr, trend, 4, cfg)[0] == phase


@pytest.mark.parametrize("g, om, crr, confidence", [
    (0.30, 0.20, 0.10, "normal"), (0.119, 0.20, 0.10, "low"), (0.30, 0.019, 0.10, "low"),
    (0.30, 0.20, 0.33, "low"), (0.30, 0.20, None, "low"),
])
def test_confidence(cfg, g, om, crr, confidence):
    assert classify(g, om, crr, 0.0, 4, cfg)[1] == confidence


def test_short_history_has_no_phase(cfg):
    assert classify(0.2, 0.2, 0.1, 0.0, 1, cfg)[0] is None
    assert classify(None, 0.2, 0.1, 0.0, 4, cfg)[0] is None


@pytest.mark.parametrize("symbol, phase", [("STRT", 1), ("HYPR", 2), ("LEVR", 3), ("MATR", 4), ("DECL", 5)])
def test_fixture_for_each_phase(run, symbol, phase):
    a = run(symbol)
    assert a.phase.phase == phase
    assert len(a.phase.signals) == 3 and all(s["figure"].ok for s in a.phase.signals[:2])


def test_override_changes_methods_and_weights(run):
    a = run("MATR", ov=Overrides(phase=5))
    assert (a.phase.phase, a.phase.detected, a.phase.confidence) == (5, 4, "user")
    assert a.area_weights["Balance sheet"] == 0.5 and a.weights["dcf"] == 0
