"""Method and area weights (SPEC §6.5, §6.9). Weights are fixed before any score is computed."""
from __future__ import annotations

from app.core.metrics import Metrics
from app.core.overrides import Overrides
from app.data.provenance import Figure

AREAS = ["Moat", "Management", "Growth & profits", "Balance sheet"]


def method_ratings(phase: int | None, m: Metrics, cfg: dict) -> dict[str, float]:
    """Phase ratings 0-3, with sector rules applied."""
    if phase is None:
        return {k: 0 for k in cfg["method_ratings"]}
    ratings = {k: row[phase - 1] for k, row in cfg["method_ratings"].items()}
    rule = "bank" if m.is_bank else "reit" if m.is_reit else ""
    if rule:
        original = dict(ratings)
        for method, source in cfg["sector"][f"{rule}_inherit"].items():
            ratings[method] = max(original[method], original[source])
        for method in cfg["sector"][f"{rule}_off"]:
            ratings[method] = 0
    return ratings


def method_weights(ratings: dict[str, float], values: dict[str, Figure]) -> dict[str, float]:
    """Ratings normalised to 1 over the methods that produced a value."""
    usable = {k: r for k, r in ratings.items() if r > 0 and values[k].ok}
    total = sum(usable.values())
    return {k: usable.get(k, 0) / total if total else 0.0 for k in ratings}


def blend(weights: dict[str, float], values: dict[str, float | None]) -> float | None:
    parts = [(values[k], w) for k, w in weights.items() if w > 0 and values.get(k) is not None]
    total = sum(w for _, w in parts)
    return sum(v * w for v, w in parts) / total if total else None


def area_weights(phase: int | None, ov: Overrides, cfg: dict) -> tuple[dict[str, float], dict[str, float]]:
    """(phase defaults, final weights), each summing to 1. Automatic adjustments arrive in Phase 3."""
    default = {a: w / 100 for a, w in zip(AREAS, cfg["area_weights"][str(phase) if phase else "unknown"])}
    if ov.area_weights and sum(ov.area_weights.values()) > 0:
        total = sum(ov.area_weights.values())
        return default, {a: ov.area_weights.get(a, 0) / total for a in AREAS}
    return default, dict(default)
