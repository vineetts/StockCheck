"""Sector classification from Yahoo's sector and industry names (SPEC §6.5.4)."""
from __future__ import annotations


def _has(industry: str, words) -> bool:
    return any(w.lower() in industry.lower() for w in words)


def is_bank_or_insurer(industry: str, cfg: dict) -> bool:
    s = cfg["sector"]
    return _has(industry, s["bank_insurer_industries"]) and not _has(industry, s["bank_insurer_excluded"])


def is_reit(industry: str, cfg: dict) -> bool:
    return _has(industry, cfg["sector"]["reit_industries"])


def is_software(industry: str, cfg: dict) -> bool:
    return _has(industry, cfg["sector"]["software_industries"])


def is_commodity(sector: str, industry: str, cfg: dict) -> bool:
    s = cfg["sector"]
    return sector in s["commodity_sectors"] and not _has(industry, s["not_commodity_industries"])


def is_cyclical(sector: str, industry: str, cfg: dict) -> bool:
    s = cfg["sector"]
    return ((sector in s["cyclical_sectors"] or _has(industry, s["cyclical_industries"]))
            and not _has(industry, s["not_cyclical_industries"]))
