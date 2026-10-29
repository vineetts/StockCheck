"""Fair multiples: peer medians, else generic defaults, else user overrides (SPEC §6.4)."""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median

from app.core.overrides import Overrides
from app.data.company import PeerData
from app.data.provenance import Figure, calc, configured, user

FAIR_KEYS = {"pe": "P/E", "fwd_pe": "forward P/E", "pb": "P/B", "ev_ebitda": "EV/EBITDA", "ps": "P/S",
             "pgp": "P/GP", "pfcf": "P/FCF"}


def clean_median(values: list[float], cap: float) -> float | None:
    """Median of positive values below a sanity cap (drops negatives and outliers like P/E 900)."""
    v = [x for x in values if x is not None and 0 < x < cap]
    return median(v) if v else None


@dataclass
class FairMultiples:
    figures: dict[str, Figure] = field(default_factory=dict)
    source: dict[str, str] = field(default_factory=dict)  # peers | generic | user
    peers_used: list[str] = field(default_factory=list)
    peers_failed: list[str] = field(default_factory=list)
    peer_gm_median: Figure | None = None

    def get(self, key: str) -> Figure:
        return self.figures[key]

    @property
    def generic_used(self) -> list[str]:
        return [k for k, s in self.source.items() if s == "generic"]


def fair_multiples(peers: list[PeerData], cfg: dict, o: Overrides) -> FairMultiples:
    vc = cfg["valuation"]
    out = FairMultiples()
    ok = [p for p in peers if p.ok]
    out.peers_used = [p.symbol for p in ok]
    out.peers_failed = [p.symbol for p in peers if not p.ok]
    for key, name in FAIR_KEYS.items():
        if key in o.fair_multiples and o.fair_multiples[key] is not None:
            out.figures[key] = user(o.fair_multiples[key], f"fair {name}", "x")
            out.source[key] = "user"
            continue
        cap = vc["multiple_caps"][key]
        figs = [p.multiples[key] for p in ok if key in p.multiples]
        med = clean_median([f.value for f in figs if f.ok], cap)
        if med is not None:
            used = [f for f in figs if f.ok and 0 < f.value < cap]
            out.figures[key] = calc(med, f"fair {name}",
                                    f"median of {len(used)} peer {name} values (negatives and values ≥ {cap} excluded)",
                                    used, unit="x")
            out.source[key] = "peers"
        else:
            out.figures[key] = configured(vc["generic_multiples"][key], f"fair {name}", "x",
                                          note="generic default: no usable peer values. Add peers.")
            out.source[key] = "generic"
    gms = [p.gross_margin for p in ok if p.gross_margin is not None and p.gross_margin.ok]
    if gms:
        out.peer_gm_median = calc(median(f.value for f in gms), "peer median gross margin",
                                  f"median of {len(gms)} peers", gms, unit="pct")
    return out
