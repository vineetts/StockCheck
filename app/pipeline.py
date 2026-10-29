"""Single-stock pipeline, numbers-only (SPEC §3.4).

`fetch()` does the slow, network-bound work (parallel sources, reconciliation) and runs in a
background job. `analyse()` is pure, deterministic and fast, so the UI can re-run it on every
override without refetching.
"""
from __future__ import annotations

import datetime as dt
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

from app import APP_VERSION, LOGIC_VERSION
from app.core import decision as DEC
from app.core.expected_return import ExpectedReturn, expected_return
from app.core.hype import HypeTriggers, hype_triggers
from app.core.methods.catalogue import DcfInputs, MethodResult, build_dcf_inputs, run_methods
from app.core.methods.multiples import FairMultiples, fair_multiples
from app.core.metrics import Metrics, compute_metrics
from app.core.overrides import Overrides
from app.core.phase import PhaseResult, detect_phase
from app.core.scoring import (AreaScore, BusinessScore, Check, DividendSafety, area_scores, business_score,
                              dividend_safety, run_checks)
from app.core.sector import SectorInfo, classify
from app.core.wacc import Discount, build_discount
from app.core.weights import AreaWeights, MethodWeights, area_weights, method_weights
from app.data import reconcile as R
from app.data import registry
from app.data.company import CompanyData, MarketDataSource, PeerData
from app.data.edgar import EdgarSource
from app.data.provenance import Figure, flatten
from app.data.registry import Market
from app.qa.gates import GateResult, gate1

Progress = Callable[[float, str], None]


@dataclass
class Fetched:
    company: CompanyData
    peers: list[PeerData]
    recon: R.ReconReport | None
    seconds: float
    fetched_at: str


def fetch(symbol: str, peer_symbols: list[str], source: MarketDataSource, edgar: EdgarSource | None,
          cfg: dict, progress: Progress | None = None) -> Fetched:
    progress = progress or (lambda f, msg: None)
    t0 = time.perf_counter()
    progress(0.05, f"Fetching {symbol} and {len(peer_symbols)} peers")
    with ThreadPoolExecutor(max_workers=cfg["data"]["max_parallel_fetches"]) as pool:
        f_co = pool.submit(source.company, symbol)
        f_peers = [pool.submit(source.peer, p) for p in peer_symbols]
        f_cik = None
        market = registry.market_for_symbol(symbol)
        if market.key == "US" and edgar is not None and edgar.configured:
            f_cik = pool.submit(lambda: _edgar_facts(edgar, symbol))
        co = f_co.result()
        progress(0.6, "Company data fetched")
        peers = []
        for f in f_peers:
            try:
                peers.append(f.result())
            except Exception as e:  # one bad peer never sinks the run
                peers.append(PeerData("?", "not found", ok=False, error=str(e)))
        recon = None
        if market.key == "US":
            if edgar is None or not edgar.configured:
                recon = R.skipped("SEC_USER_AGENT not set in .env, so EDGAR cross-check is off")
            else:
                try:
                    facts, fetched_at, url = f_cik.result()
                    if facts is None:
                        recon = R.skipped(f"{symbol} not found in SEC EDGAR ticker list")
                    else:
                        recon = R.reconcile_us(co, facts, fetched_at, url, cfg["data"]["reconcile_tolerance"],
                                               cfg["data"]["reconcile_period_slack_days"])
                except Exception as e:
                    recon = R.failed(f"EDGAR request failed: {type(e).__name__}: {e}")
        else:
            recon = R.skipped("cross-check against report figures arrives with report fetch (Phase 3)",
                              warn=False)
    progress(0.9, "Data fetched")
    return Fetched(co, peers, recon, time.perf_counter() - t0,
                   dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat())


def _edgar_facts(edgar: EdgarSource, symbol: str):
    cik = edgar.cik_for(symbol)
    if cik is None:
        return None, None, None
    return edgar.company_facts(cik)


@dataclass
class Analysis:
    run_id: str
    run_at: str
    app_version: str
    logic_version: str
    symbol: str
    company: CompanyData
    market: Market
    sector: SectorInfo
    overrides: Overrides
    gate1: GateResult
    metrics: Metrics
    phase: PhaseResult
    area_weights: AreaWeights | None
    discount: Discount
    fair_multiples: FairMultiples
    dcf_inputs: DcfInputs
    methods: dict[str, MethodResult]
    method_weights: MethodWeights
    fair_value: Figure
    checks: list[Check]
    areas: dict[str, AreaScore]
    business: BusinessScore
    dividend_safety: DividendSafety | None
    hype: HypeTriggers
    mos: DEC.Mos
    call: DEC.ValuationCall
    expected_return: ExpectedReturn
    decision: DEC.Decision
    qa_confidence: str
    peers: list[PeerData]
    recon: R.ReconReport | None
    notes: list[str] = field(default_factory=list)
    compute_seconds: float = 0.0
    fetch_seconds: float = 0.0
    mode: str = "numbers-only"

    def provenance(self) -> list[Figure]:
        """Every figure displayed or used, with inputs, for the QA & sources tab."""
        figs = [self.company.price, self.company.shares, self.company.fx, self.fair_value,
                self.call.gap, self.call.score, self.business.value, self.expected_return.value,
                self.expected_return.excess, self.discount.rate]
        figs += list(self.metrics.f.values())
        figs += [m.value for m in self.methods.values()]
        for series in self.company.statements.values():
            figs += list(series.values())
        return flatten(figs)


def analyse(fetched: Fetched, overrides: Overrides | None, cfg: dict) -> Analysis:
    t0 = time.perf_counter()
    o = overrides or Overrides()
    co = fetched.company
    market = registry.MARKETS.get(co.market_key, registry.market_for_symbol(co.symbol))
    sector = classify(co.sector, co.industry, cfg)
    g1 = gate1(co, fetched.recon)

    m = compute_metrics(co, cfg, sector, o.maintenance_capex)
    ph = detect_phase(m, cfg, o.phase)
    phase = ph.phase
    insufficient = int(m.val("years") or 0) < cfg["phase"]["min_years"]

    # §6.9.2: weights are fixed BEFORE any score is computed
    aw = area_weights(phase, cfg, adjustments=[], override=o.area_weights)

    disc = build_discount(co, market, m["debt"], cfg, o)
    fair = fair_multiples(fetched.peers, cfg, o)
    dcf_in = build_dcf_inputs(co, m, sector, disc, cfg, o)
    methods = run_methods(co, m, sector, disc, fair, dcf_in, cfg)
    mw = method_weights(phase, methods, sector, cfg, o.method_weights)
    fv = DEC.blend_fair_value(methods, mw, co.currency)

    checks = run_checks(m, phase, sector, disc.rate.value, cfg)
    areas = area_scores(co, m, checks, disc.rate.value, fair.peer_gm_median, cfg, o.area_scores)
    biz = business_score(areas, aw)
    ds = dividend_safety(m, cfg)

    hype = hype_triggers(co, m, fair, methods, cfg)
    mos = DEC.required_mos(phase, sector, market, m, areas, hype, cfg)
    call = DEC.valuation_call(fv, co.price, mos.value, cfg)
    er = expected_return(co.price, dcf_in, disc.wacc, mw.weight("dcf") > 0, cfg)
    dec = DEC.decide(g1.block_reasons, insufficient, phase, biz.value, call, cfg, o.min_business_buy)
    dec.fragile, dec.fragile_detail = DEC.fragile_check(methods, mw, co.price, mos.value, call.label,
                                                        co.currency, cfg)

    qa_conf = "n/a (blocked)" if g1.blocked else ("Medium" if g1.warnings else "High")

    notes = []
    if sector.banner:
        notes.append(sector.banner)
    if ph.confidence == "low" and not ph.overridden:
        notes.append("This company sits near a phase boundary (" + "; ".join(ph.near) +
                     "). Confirm the phase on the Phase tab or override it.")
    if fair.generic_used and not fetched.peers:
        strength = "strongly " if phase in (1, 2) else ""
        notes.append(f"No peers: fair multiples use generic defaults, which {strength}limit the multiple-based "
                     "values. Add peer tickers.")
    elif fair.generic_used:
        notes.append("Peers gave no usable value for: " + ", ".join(fair.generic_used) + "; generic defaults used.")
    if fair.peers_failed:
        notes.append("Peers not found: " + ", ".join(fair.peers_failed))
    if insufficient:
        notes.append("Less than two years of history: phase unknown, analysis limited, decision capped at Watch.")
    notes += mos.reminders

    return Analysis(
        run_id=uuid.uuid4().hex[:12], run_at=dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        app_version=APP_VERSION, logic_version=LOGIC_VERSION, symbol=co.symbol, company=co, market=market,
        sector=sector, overrides=o, gate1=g1, metrics=m, phase=ph, area_weights=aw, discount=disc,
        fair_multiples=fair, dcf_inputs=dcf_in, methods=methods, method_weights=mw, fair_value=fv, checks=checks,
        areas=areas, business=biz, dividend_safety=ds, hype=hype, mos=mos, call=call, expected_return=er,
        decision=dec, qa_confidence=qa_conf, peers=fetched.peers, recon=fetched.recon, notes=notes,
        compute_seconds=time.perf_counter() - t0, fetch_seconds=fetched.seconds)


def summary(a: Analysis) -> dict:
    """JSON-safe headline, stored with the job (and later in run_log)."""
    def v(f: Figure):
        return f.value if f is not None else None
    return {"symbol": a.symbol, "name": a.company.name, "run_id": a.run_id, "run_at": a.run_at,
            "phase": a.phase.phase, "phase_confidence": a.phase.confidence, "business": v(a.business.value),
            "valuation_score": v(a.call.score), "fair_value": v(a.fair_value), "price": v(a.company.price),
            "mos": a.mos.value, "call": a.call.label, "decision": a.decision.decision,
            "expected_return": v(a.expected_return.value), "qa_confidence": a.qa_confidence,
            "blocked": a.gate1.blocked, "fetch_seconds": a.fetch_seconds, "compute_seconds": a.compute_seconds,
            "app_version": a.app_version, "logic_version": a.logic_version}
