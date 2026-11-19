"""Two-source reconciliation (SPEC §5.4).

US stocks: Yahoo statements are compared with SEC EDGAR companyfacts for revenue, net income,
operating cash flow, total debt and shares. Differences beyond the tolerance are flagged and the
EDGAR figure replaces the Yahoo one (EDGAR wins for US filings), with provenance recording both.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from app.data import edgar as E
from app.data.company import CompanyData
from app.data.provenance import EDGAR, calc, fig

RECONCILED = ("revenue", "net_income", "ocf", "debt", "shares")


@dataclass
class ReconItem:
    concept: str
    period: str
    yahoo: float | None
    edgar: float | None
    diff: float | None  # relative difference |y - e| / |e|
    status: str  # match | mismatch | edgar_missing
    replaced: bool = False
    edgar_tag: str | None = None


@dataclass
class ReconReport:
    status: str  # done | skipped | failed
    reason: str = ""
    items: list[ReconItem] = field(default_factory=list)
    url: str | None = None
    tolerance: float = 0.02
    warn: bool = True  # False when the check is simply not applicable yet (non-US in Phase 1)

    @property
    def compared(self) -> list[ReconItem]:
        return [i for i in self.items if i.status in ("match", "mismatch")]

    @property
    def mismatches(self) -> list[ReconItem]:
        return [i for i in self.items if i.status == "mismatch"]

    @property
    def mismatch_rate(self) -> float | None:
        c = self.compared
        return len(self.mismatches) / len(c) if c else None


def _match_period(period: str, edgar_vals: dict[str, dict], slack_days: int) -> dict | None:
    if period in edgar_vals:
        return edgar_vals[period]
    p = dt.date.fromisoformat(period)
    best, best_gap = None, None
    for end, v in edgar_vals.items():
        gap = abs((dt.date.fromisoformat(end) - p).days)
        if gap <= slack_days and (best_gap is None or gap < best_gap):
            best, best_gap = v, gap
    return best


def reconcile_us(co: CompanyData, facts: dict, fetched_at: str, url: str, tolerance: float,
                 slack_days: int) -> ReconReport:
    """Compare and apply EDGAR-wins. Mutates co.statements for mismatched values."""
    if co.fin_currency != "USD" or co.currency != "USD":
        return ReconReport("skipped", f"reports in {co.fin_currency}, not USD", url=url, tolerance=tolerance)
    report = ReconReport("done", url=url, tolerance=tolerance)
    for concept in RECONCILED:
        edgar_vals = E.debt_values(facts) if concept == "debt" else E.concept_values(facts, concept)
        series = co.statements.get(concept, {})
        for period, yfig in list(series.items()):
            if not yfig.ok:
                continue
            ev = _match_period(period, edgar_vals, slack_days)
            yahoo_val = yfig.value
            lease = None
            if concept == "debt":
                lease = co.statements.get("lease_obligations", {}).get(period)
                if lease is not None and lease.ok:
                    yahoo_val = yfig.value - lease.value
            if ev is None:
                report.items.append(ReconItem(concept, period, yahoo_val, None, None, "edgar_missing"))
                continue
            e_val = ev["value"]
            diff = abs(yahoo_val - e_val) / abs(e_val) if e_val else (0.0 if yahoo_val == 0 else 1.0)
            ok = diff <= tolerance
            item = ReconItem(concept, period, yahoo_val, e_val, diff, "match" if ok else "mismatch",
                             edgar_tag=ev.get("tag"))
            report.items.append(item)
            if ok:
                continue
            efig = fig(e_val, EDGAR, f"{ev.get('tag')} ({ev.get('form')}, accession {ev.get('accn')})",
                       unit=yfig.unit, label=concept, period=period, as_of=ev.get("filed"),
                       fetched_at=fetched_at, url=url,
                       note=f"replaces Yahoo value {yahoo_val:,.0f} ({diff:.1%} difference)")
            if concept == "debt" and lease is not None and lease.ok:
                new = calc(e_val + lease.value, "debt", "EDGAR debt (ex leases) + Yahoo lease obligations",
                           [efig, lease], unit=yfig.unit, period=period,
                           note=f"replaces Yahoo total debt {yfig.value:,.0f}")
            else:
                new = efig
            series[period] = new
            item.replaced = True
    return report


def skipped(reason: str, warn: bool = True) -> ReconReport:
    return ReconReport("skipped", reason, warn=warn)


def failed(reason: str) -> ReconReport:
    return ReconReport("failed", reason)

