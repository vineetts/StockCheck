"""Industry classification used by sector rules (§6.5.4), MoS (§6.10.1) and checks (§6.7)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SectorInfo:
    bank: bool = False
    insurer: bool = False
    reit: bool = False
    miner: bool = False
    cyclical: bool = False
    software: bool = False

    @property
    def financial(self) -> bool:
        return self.bank or self.insurer

    @property
    def banner(self) -> str | None:
        if self.financial:
            return ("Bank or insurer: free-cash-flow methods are replaced by P/B and a return-on-equity "
                    "value; balance-sheet checks have limited applicability without capital ratios.")
        if self.reit:
            return ("REIT: book value is used as a NAV proxy, and dividend cover uses funds from "
                    "operations (estimated as net income + depreciation).")
        if self.miner:
            return ("Miner or commodity producer: earnings and cash-flow methods use mid-cycle values "
                    "(average of available years). Results are cyclical.")
        return None


def _has(text: str, words: list[str]) -> bool:
    t = (text or "").lower()
    return any(w in t for w in words)


def classify(sector: str, industry: str, cfg: dict) -> SectorInfo:
    ind = cfg["industry"]
    industry_l = (industry or "").lower()
    return SectorInfo(
        bank=_has(industry_l, ind["banks"]),
        insurer=_has(industry_l, ind["insurers"]),
        reit=_has(industry_l, ind["reits"]),
        miner=_has(industry_l, ind["miners"]),
        cyclical=_has(industry_l, ind["cyclical"]) or (sector or "").lower() in ind["cyclical_sectors"],
        software=_has(industry_l, ind["software"]),
    )
