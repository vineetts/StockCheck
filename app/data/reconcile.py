"""Two-source check of Yahoo against EDGAR for US filings (SPEC §5.4).

The EDGAR figure wins. Two cases are not simply replaced, because the difference more
likely comes from definitions than from an error (see DECISIONS.md):
- debt, which is assembled from several EDGAR tags, when the gap is large;
- the share count, when the gap is too large to be buybacks or issuance: this blocks.
"""
from __future__ import annotations

from datetime import date

from app.data.company import Company, ReconItem, _with_derived_fcf
from app.data.provenance import Figure

# Part of the Yahoo figure that EDGAR's figure does not include: Yahoo counts leases as debt.
OFFSETS = {"debt": "leases"}


def _match(period: str, facts: dict, days: int):
    target = date.fromisoformat(period)
    near = [(abs((date.fromisoformat(e) - target).days), e) for e in facts]
    best = min(near, default=None)
    return best[1] if best and best[0] <= days else None


def reconcile(c: Company, edgar: dict, cfg: dict, today: date, split: tuple[str, float] | None = None,
              fetched_at: str = "", skip: tuple = ()) -> None:
    """Compare, record every comparison in `c.recon`, and replace mismatched values in place."""
    rc = cfg["reconcile"]
    tol = rc["tolerance"]
    if c.fin_currency == "USD" == c.currency:
        for concept in ("revenue", "net_income_total", "ocf", "debt"):
            facts = edgar.get(concept) or {}
            if concept in skip:
                continue
            for period, fig in list(c.series.get(concept, {}).items()):
                end = _match(period, facts, rc["period_match_days"])
                if end is None:
                    continue
                offset = c.series.get(OFFSETS.get(concept, ""), {}).get(period)
                extra = offset.value if offset else 0.0
                _compare(c, concept, period, fig, extra, offset, facts[end], end, tol,
                         rc["debt_override_max_gap"] if concept == "debt" else None, fetched_at)
    _shares(c, edgar.get("shares") or {}, rc, today, split, fetched_at)


def _gap(a: float, b: float) -> float:
    return abs(a - b) / abs(b) if b else (0.0 if a == b else 1.0)


def _compare(c, concept, period, fig, extra, offset, fact, end, tol, max_gap, fetched_at):
    mine, theirs = fig.value - extra, float(fact["value"])
    gap = _gap(mine, theirs)
    if gap <= tol:
        c.recon.append(ReconItem(concept, period, mine, theirs, gap, "match"))
        return
    if max_gap is not None and gap > max_gap:
        c.recon.append(ReconItem(concept, period, mine, theirs, gap, "unresolved",
                                 "Too far apart to be the same definition, so the Yahoo figure is kept."))
        return
    edgar_fig = Figure(theirs, source="SEC EDGAR", field=fact["field"], period=period, as_of=end,
                       fetched_at=fetched_at, url=fact["url"])
    new = edgar_fig
    if extra:
        new = Figure(theirs + extra, formula="EDGAR debt + leases reported by Yahoo",
                     inputs=(("EDGAR debt", edgar_fig), ("leases", offset)), period=period)
    c.series[concept][period] = new
    if concept == "net_income_total":
        common = c.series["net_income"].get(period)
        if common:
            preferred = common.value - fig.value
            c.series["net_income"][period] = edgar_fig if not preferred else Figure(
                theirs + preferred, formula="EDGAR net income + Yahoo's adjustment for preferred dividends",
                inputs=(("EDGAR net income", edgar_fig), ("Yahoo common", common), ("Yahoo net income", fig)),
                period=period)
    if concept == "ocf" and period in c.series["capex"]:
        c.series["fcf"].pop(period, None)
        c.series["fcf"] = _with_derived_fcf(c.series)
    c.recon.append(ReconItem(concept, period, mine, theirs, gap, "replaced", "The EDGAR figure is used."))


def _shares(c, facts, rc, today, split, fetched_at):
    fig = c.fact("shares")
    if not facts or not fig.ok:
        return
    end, fact = next(iter(facts.items()))
    if (today - date.fromisoformat(end)).days > rc["shares_max_age_days"]:
        return                      # companies with several share classes stop reporting one total
    theirs, note = float(fact["value"]), ""
    if split and split[0] > end and split[1]:
        theirs, note = theirs * split[1], f" EDGAR count adjusted for the split on {split[0]}."
    gap = _gap(fig.value, theirs)
    if gap <= rc["tolerance"]:
        c.recon.append(ReconItem("shares", end, fig.value, theirs, gap, "match", note.strip()))
    elif gap > rc["shares_block_gap"]:
        c.recon.append(ReconItem("shares", end, fig.value, theirs, gap, "blocked",
                                 "The two share counts are too far apart to use either." + note))
    else:
        c.facts["shares"] = Figure(theirs, source="SEC EDGAR", field=fact["field"], as_of=end,
                                   fetched_at=fetched_at, url=fact["url"])
        c.recon.append(ReconItem("shares", end, fig.value, theirs, gap, "replaced", "The EDGAR figure is used." + note))
