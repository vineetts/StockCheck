"""Ticker resolution (SPEC §5.2): local codes, full Yahoo symbols, or a company name."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from app.data import registry

_TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-=^&]{0,14}$")


@dataclass
class Resolution:
    symbol: str | None
    market_key: str | None
    how: str  # "symbol" | "local code" | "name search" | "not found"
    candidates: list[dict] = field(default_factory=list)
    message: str = ""


def to_symbol(raw: str, market_key: str | None = None) -> str:
    """Local code + market -> Yahoo symbol. Full symbols pass through. US dots -> dashes."""
    s = raw.strip().upper().replace(" ", "")
    if not s:
        return ""
    if registry.has_known_suffix(s):
        return s
    m = registry.MARKETS.get(market_key or "US", registry.MARKETS["US"])
    if m.suffix == "":
        return s.replace(".", "-")  # BRK.B -> BRK-B
    return s + m.suffix


def looks_like_ticker(raw: str) -> bool:
    s = raw.strip()
    return bool(s) and " " not in s and bool(_TICKER_RE.match(s.upper())) and (
        s.upper() == s or any(ch.isdigit() for ch in s) or len(s) <= 5)


def resolve(raw: str, market_key: str | None = None,
            search: Callable[[str], list[dict]] | None = None) -> Resolution:
    raw = (raw or "").strip()
    if not raw:
        return Resolution(None, None, "not found", message="Enter a ticker or company name.")
    if looks_like_ticker(raw):
        sym = to_symbol(raw, market_key)
        how = "symbol" if registry.has_known_suffix(raw.upper()) else "local code"
        return Resolution(sym, registry.market_for_symbol(sym).key, how)
    if search is None:
        return Resolution(None, None, "not found", message="Name search is unavailable.")
    try:
        cands = [c for c in search(raw) if c.get("symbol")]
    except Exception as e:  # graceful: the user can type the ticker instead
        return Resolution(None, None, "not found", message=f"Name search failed: {e}")
    equities = [c for c in cands if (c.get("type") or "").upper() in ("EQUITY", "ETF", "")]
    if market_key:
        m = registry.MARKETS.get(market_key)
        pref = [c for c in equities if m and registry.market_for_symbol(c["symbol"]).key == m.key]
        equities = pref + [c for c in equities if c not in pref]  # §5.2 prefer the user's market
    if not equities:
        return Resolution(None, None, "not found", cands, f"No listed company matched '{raw}'.")
    top = equities[0]["symbol"]
    return Resolution(top, registry.market_for_symbol(top).key, "name search", equities)
