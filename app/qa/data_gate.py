"""Gate 1: is the data good enough to decide on? (SPEC §11.2)"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.data.company import Company


@dataclass
class GateItem:
    check: str
    status: str                 # pass, warn, block, not run
    detail: str


def run(c: Company, cfg: dict, today: date) -> list[GateItem]:
    out: list[GateItem] = []

    def critical(name, ok, detail, reason):
        out.append(GateItem(name, "pass" if ok else "block", detail if ok else reason))

    price, shares = c.fact("price"), c.fact("shares")
    critical("Price", price.ok and price.value > 0, "available", price.reason or "the price is zero")
    critical("Price currency", bool(c.currency), c.currency, "the source did not say which currency the price is in")
    critical("Shares outstanding", shares.ok, "available", shares.reason)
    years = len(c.series.get("revenue") or {})
    no_fx = "fx" in c.facts and not c.facts["fx"].ok
    critical("Income statement", years >= 1, f"{years} annual periods",
             c.facts["fx"].reason if no_fx else "no annual income statement with revenue")
    if c.quote_type and c.quote_type != "EQUITY":
        out.append(GateItem("Security type", "block",
                            f"{c.quote_type} is not a company share. Funds are handled in the portfolio (Phase 4)."))

    for s in c.sources:
        if s.status == "stale":
            out.append(GateItem(f"Freshness: {s.name}", "warn", f"could not be refreshed, using data from {s.fetched_at} ({s.detail})"))
        elif s.status == "failed":
            out.append(GateItem(f"Source: {s.name}", "warn", s.detail))
        elif s.status in ("assumed", "not set up"):
            out.append(GateItem(s.name, "warn", s.detail))
        elif s.status == "skipped":
            out.append(GateItem(f"Source: {s.name}", "not run", s.detail))
        else:
            out.append(GateItem(f"Freshness: {s.name}", "pass", f"{s.status}, {s.fetched_at}"))
    if years:
        newest = max(c.series["revenue"])
        months = (today - date.fromisoformat(newest)).days / 30.44
        old = months > cfg["data"]["statement_stale_months"]
        out.append(GateItem("Age of statements", "warn" if old else "pass", f"newest annual period ends {newest}"))

    labels = {"match": "pass", "replaced": "warn", "unresolved": "warn", "blocked": "block"}
    matches = [r for r in c.recon if r.status == "match"]
    if matches:
        out.append(GateItem("Two-source check", "pass", f"{len(matches)} of {len(c.recon)} figures agree with SEC EDGAR"))
    for r in c.recon:
        if r.status != "match":
            out.append(GateItem(f"Two-source check: {r.concept.replace('_', ' ')} {r.period}", labels[r.status],
                                f"Yahoo {r.yahoo:,.0f} vs EDGAR {r.other:,.0f}, {r.gap:.1%} apart. {r.detail}"))
    if not c.recon:
        out.append(GateItem("Two-source check", "not run", "no figures from a second source to compare"))
    return out


def blocked(items: list[GateItem]) -> list[str]:
    return [f"{i.check}: {i.detail}" for i in items if i.status == "block"]


def confidence(items: list[GateItem]) -> str:
    if any(i.status == "block" for i in items):
        return "Blocked"
    return "Medium" if any(i.status == "warn" for i in items) else "High"
