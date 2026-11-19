"""Opt-in live contract tests (§14.1.9): `pytest -m live`. Needs internet access to Yahoo and SEC,
and SEC_USER_AGENT in .env for the EDGAR tests."""
import time

import pytest

from app.core.overrides import Overrides
from app.pipeline import analyse, fetch

pytestmark = pytest.mark.live


@pytest.mark.parametrize("symbol", ["AAPL", "BHP.AX", "SHEL.L"])
def test_yahoo_shapes(live, symbol):
    co = live.source.company(symbol)
    assert co.price.ok and co.price.value > 0
    assert co.shares.ok
    assert len(co.s("revenue")) >= 3, "expected ≥ 3 annual revenue figures"
    for concept in ("net_income", "ocf", "operating_income"):
        assert co.s(concept), f"no {concept} rows: Yahoo row labels may have changed"
    assert co.fx.ok
    assert all(s.ok for s in co.sources), [s.error for s in co.sources]


def test_gbp_minor_units_live(live):
    co = live.source.company("SHEL.L")
    assert co.currency == "GBP" and 1 < co.price.value < 1000  # pounds, not pence


def test_edgar_reconciliation_live(live):
    if not live.edgar.configured:
        pytest.skip("SEC_USER_AGENT not set")
    f = fetch("AAPL", [], live.source, live.edgar, live.cfg)
    assert f.recon.status == "done" and f.recon.compared
    print(f"\nAAPL reconciliation mismatch rate: {f.recon.mismatch_rate:.0%} of {len(f.recon.compared)}")
    for i in f.recon.mismatches:
        print(f"  {i.concept} {i.period}: Yahoo {i.yahoo:,.0f} vs EDGAR {i.edgar:,.0f} ({i.diff:.1%})")


def test_numbers_only_run_under_15_seconds_live(live):
    t0 = time.perf_counter()
    f = fetch("MSFT", ["GOOGL", "ORCL", "CRM"], live.source, live.edgar, live.cfg)
    a = analyse(f, Overrides(peers=["GOOGL", "ORCL", "CRM"]), live.cfg)
    elapsed = time.perf_counter() - t0
    print(f"\nMSFT numbers-only run: {elapsed:.1f} s (fetch {f.seconds:.1f} s), decision {a.decision.decision}")
    assert elapsed < 15
