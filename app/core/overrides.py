"""User overrides on automatically derived values (SPEC §1.2, §8.1). Persisted on Save (Phase 2)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class Overrides:
    phase: int | None = None
    method_weights: dict[str, float] | None = None  # custom weights, percent by method key
    area_weights: dict[str, float] | None = None  # percent by area name
    area_scores: dict[str, float] = field(default_factory=dict)  # area name -> 0..5
    min_business_buy: float | None = None
    fair_multiples: dict[str, float] = field(default_factory=dict)  # pe, fwd_pe, pb, ev_ebitda, ps, pgp, pfcf
    peers: list[str] = field(default_factory=list)
    # assumptions
    rf: float | None = None
    erp: float | None = None
    beta: float | None = None
    cost_of_debt: float | None = None
    tax_rate: float | None = None
    discount_rate: float | None = None
    dcf_growth: float | None = None
    dcf_years: int | None = None
    terminal_growth: float | None = None
    dcf_fade: bool | None = None
    fcf_base: str | None = None  # "latest" | "average3"
    maintenance_capex: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Overrides":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in (d or {}).items() if k in known})
