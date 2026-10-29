"""Phase-to-method weights (SPEC §6.5) and area weights (§6.9)."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.core.methods.catalogue import FCF_METHODS, MethodResult
from app.core.sector import SectorInfo


@dataclass
class MethodWeight:
    key: str
    rating: int | None  # None = check only
    weight: float  # percent of fair value, 0 when not used
    note: str = ""


@dataclass
class MethodWeights:
    rows: dict[str, MethodWeight]
    mode: str  # phase | custom | none
    note: str = ""

    def weight(self, key: str) -> float:
        r = self.rows.get(key)
        return r.weight if r else 0.0

    @property
    def total(self) -> float:
        return sum(r.weight for r in self.rows.values())


def phase_ratings(phase: int, sector: SectorInfo, cfg: dict) -> dict[str, tuple[int | None, str]]:
    vc = cfg["valuation"]
    cap = vc["estimated_method_cap"]
    out: dict[str, tuple[int | None, str]] = {}
    for key, ratings in vc["matrix"].items():
        r = ratings[phase - 1]
        note = ""
        if r is not None and key in vc["estimated_methods"] and r > cap:
            r, note = cap, f"estimated method: capped at {cap}"
        out[key] = (r, note)
    if sector.financial:
        dcf_r = out["dcf"][0] or 0
        pfcf_r = out["pfcf"][0] or 0
        out["roe_pb"] = (dcf_r, "banks/insurers: takes the DCF rating")
        if pfcf_r > (out["book"][0] or 0):
            out["book"] = (pfcf_r, "banks/insurers: takes the P/FCF rating")
        for k in FCF_METHODS:
            out[k] = (0, "not meaningful for banks and insurers")
    if sector.reit and (out["book"][0] or 0) < vc["reit_book_min_rating"]:
        out["book"] = (vc["reit_book_min_rating"], "REIT: book value as NAV proxy")
    return out


def method_weights(phase: int | None, results: dict[str, MethodResult], sector: SectorInfo, cfg: dict,
                   custom: dict[str, float] | None = None) -> MethodWeights:
    """Normalise ratings to weights summing to 100% over methods that produced a value (§6.5.1)."""
    if custom:
        raw = {k: max(float(w), 0.0) for k, w in custom.items() if k in results and k != "reverse_dcf"}
        usable = {k: w for k, w in raw.items() if results[k].has_value and w > 0}
        total = sum(usable.values())
        rows = {k: MethodWeight(k, None, (usable.get(k, 0.0) / total * 100) if total else 0.0,
                                "custom" if k in usable else ("no value" if raw.get(k) else ""))
                for k in results}
        dropped = [k for k, w in raw.items() if w > 0 and k not in usable]
        note = "Custom weights" + (f"; ignored (no value): {', '.join(dropped)}" if dropped else "")
        return MethodWeights(rows, "custom" if total else "none", note)
    if phase is None:
        rows = {k: MethodWeight(k, None, 0.0, "phase unknown") for k in results}
        return MethodWeights(rows, "none", "Phase unknown: no phase weights. Set the phase or use custom weights.")
    ratings = phase_ratings(phase, sector, cfg)
    usable = {k: ratings[k][0] for k in results
              if ratings.get(k, (None, ""))[0] and results[k].has_value}
    total = sum(usable.values())
    rows = {}
    for k in results:
        r, note = ratings.get(k, (0, ""))
        w = usable[k] / total * 100 if k in usable and total else 0.0
        if r and k not in usable:
            note = (note + "; " if note else "") + "rated but no value"
        rows[k] = MethodWeight(k, r, w, note)
    return MethodWeights(rows, "phase" if total else "none",
                         "" if total else "None of the methods rated for this phase produced a value.")


# ---------------------------------------------------------------------- area weights
@dataclass
class Adjustment:
    source: str  # industry | report | market
    area: str
    delta: float
    reason: str


@dataclass
class AreaWeights:
    default: dict[str, float]
    adjustments: list[Adjustment] = field(default_factory=list)
    adjusted: dict[str, float] = field(default_factory=dict)
    override: dict[str, float] | None = None

    @property
    def final(self) -> dict[str, float]:
        return self.override or self.adjusted


def _renormalise(w: dict[str, float]) -> dict[str, float]:
    t = sum(max(v, 0) for v in w.values())
    return {k: max(v, 0) / t * 100 if t else 0.0 for k, v in w.items()}


def area_weights(phase: int | None, cfg: dict, adjustments: list[Adjustment] | None = None,
                 override: dict[str, float] | None = None) -> AreaWeights | None:
    """Phase defaults + automatic adjustments (capped, applied before any score) + user override.
    Automatic adjustment rules arrive in Phase 3; this applies whatever list it is given."""
    ac = cfg["areas"]
    if phase is None and not override:
        return None
    default = dict(ac["phase_weights"][phase]) if phase else {a: 25.0 for a in ac["names"]}
    adjs = list(adjustments or [])
    per_source: dict[tuple[str, str], float] = {}
    for a in adjs:
        per_source[(a.source, a.area)] = per_source.get((a.source, a.area), 0.0) + a.delta
    totals: dict[str, float] = {}
    for (src, area), d in per_source.items():
        d = max(-ac["adjust_cap_per_source"], min(ac["adjust_cap_per_source"], d))
        totals[area] = totals.get(area, 0.0) + d
    adjusted = {a: default[a] + max(-ac["adjust_cap_total"], min(ac["adjust_cap_total"], totals.get(a, 0.0)))
                for a in default}
    return AreaWeights(default, adjs, _renormalise(adjusted), _renormalise(override) if override else None)
