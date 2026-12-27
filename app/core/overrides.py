"""Everything the user can override (SPEC §1.3, §6). Held in the UI session until Phase 2 adds Save."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Overrides:
    phase: int | None = None
    method_weights: dict[str, float] | None = None          # custom weights by method key
    area_weights: dict[str, float] | None = None
    area_scores: dict[str, float] = field(default_factory=dict)
    fair_multiples: dict[str, float] = field(default_factory=dict)
    min_business: float | None = None
    mos: float | None = None
    # discount rate
    rf: float | None = None
    erp: float | None = None
    beta: float | None = None
    kd: float | None = None
    tax: float | None = None
    wacc: float | None = None
    # forecast
    growth: float | None = None
    years: int | None = None
    terminal_growth: float | None = None
    fade: bool | None = None
    fcf_base: str = "auto"                                  # auto, latest, avg3, average
    maintenance_capex: float | None = None
    # inputs that agents will supply in Phase 3
    tam: dict | None = None                                 # tam, share, margin, pe, years
    replacement_value: float | None = None
    sum_of_parts_value: float | None = None
