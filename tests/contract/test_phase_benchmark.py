"""Phase benchmark (§14.1.4): ≥ 40 real AU and US companies with uncontroversial phases; target ≥ 80%
agreement. Live data: `pytest -m live tests/contract/test_phase_benchmark.py -s`. Misses are printed
and written to tests/contract/phase_benchmark_results.csv for review (record them in DECISIONS.md)."""
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.core.metrics import compute_metrics
from app.core.phase import detect_phase
from app.core.sector import classify

HERE = Path(__file__).parent


def load():
    with open(HERE / "phase_benchmark.csv") as f:
        return list(csv.DictReader(f))


def test_benchmark_list_is_big_enough():
    rows = load()
    assert len(rows) >= 40
    assert any(r["symbol"].endswith(".AX") for r in rows) and any("." not in r["symbol"] for r in rows)
    assert {int(r["expected_phase"]) for r in rows} == {1, 2, 3, 4, 5}


@pytest.mark.live
def test_phase_agreement(live):
    rows = load()

    def one(r):
        try:
            co = live.source.company(r["symbol"])
            m = compute_metrics(co, live.cfg, classify(co.sector, co.industry, live.cfg))
            ph = detect_phase(m, live.cfg)
            return {**r, "detected": ph.phase, "confidence": ph.confidence, "rule": ph.rule,
                    "g": m.val("rev_cagr"), "om": m.val("op_margin_latest"), "crr": m.val("capital_return_ratio"),
                    "error": ""}
        except Exception as e:
            return {**r, "detected": None, "confidence": "", "rule": "", "g": None, "om": None, "crr": None,
                    "error": f"{type(e).__name__}: {e}"}

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(one, rows))
    with open(HERE / "phase_benchmark_results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(results[0]))
        w.writeheader()
        w.writerows(results)
    hits = [r for r in results if r["detected"] == int(r["expected_phase"])]
    rate = len(hits) / len(results)
    print(f"\nPhase agreement: {len(hits)}/{len(results)} = {rate:.0%}")
    for r in results:
        if r["detected"] != int(r["expected_phase"]):
            print(f"  MISS {r['symbol']}: expected {r['expected_phase']}, got {r['detected']} ({r['rule']}; "
                  f"g={r['g']}, om={r['om']}, crr={r['crr']}) {r['error']}")
    assert rate >= 0.80
