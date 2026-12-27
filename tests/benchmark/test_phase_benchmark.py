import json

import pytest

from app.core.phase import classify
from tests.benchmark.companies import COMPANIES, TARGET
from tests.benchmark.record import RECORDING


def test_benchmark_covers_enough_companies():
    assert len(COMPANIES) >= 40 and set(COMPANIES.values()) == {1, 2, 3, 4, 5}
    assert any(s.endswith(".AX") for s in COMPANIES) and any("." not in s for s in COMPANIES)


@pytest.mark.skipif(not RECORDING.exists(), reason="not recorded yet: python -m tests.benchmark.record")
def test_phase_agreement(cfg):
    rows = json.loads(RECORDING.read_text())["companies"]
    assert len(rows) >= 40
    misses = {}
    for symbol, r in rows.items():
        got = classify(r["growth"], r["op_margin"], r["capital_return"], r["margin_trend"], r["years"], cfg)[0]
        if got != COMPANIES[symbol]:
            misses[symbol] = f"expected {COMPANIES[symbol]}, got {got}"
    agreement = 1 - len(misses) / len(rows)
    assert agreement >= TARGET, f"{agreement:.0%} agreement. Misses: {misses}"
