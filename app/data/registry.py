"""Market registry and ticker resolution (SPEC §4.1, §5.2)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.config import config

MINOR_UNITS = {"GBp": ("GBP", 100), "GBX": ("GBP", 100), "ZAc": ("ZAR", 100), "ILA": ("ILS", 100)}


@dataclass(frozen=True)
class Market:
    key: str
    name: str
    suffix: str
    currency: str
    rf: float
    erp: float
    tg: float
    tax: float
    cadence: str
    reports: str
    discovery: bool
    emerging: bool
    tz: str
    hours: tuple
    example: str


def markets(cfg: dict | None = None) -> dict[str, Market]:
    entries = (cfg or config())["markets"]
    return {k: Market(key=k, **{**v, "hours": tuple(v["hours"])}) for k, v in entries.items()}


def market_of(symbol: str, cfg: dict | None = None) -> Market:
    ms = markets(cfg)
    for m in sorted(ms.values(), key=lambda m: -len(m.suffix)):
        if m.suffix and symbol.upper().endswith(m.suffix):
            return m
    return next(m for m in ms.values() if not m.suffix)


def to_symbol(raw: str, market: Market, cfg: dict | None = None) -> str:
    """Local code or full Yahoo symbol to a Yahoo symbol. Full symbols pass through."""
    s = raw.strip().upper().replace(" ", "")
    if not re.fullmatch(r"[\^A-Z0-9][A-Z0-9.\-=&]{0,19}", s):       # M&M.NS is a real symbol
        return ""
    if market_of(s, cfg).suffix:
        return s
    if not market.suffix:
        return s.replace(".", "-")      # BRK.B -> BRK-B
    return s + market.suffix


def major_currency(ccy: str) -> tuple[str, int]:
    """(currency, divisor): pence become pounds, and so on."""
    if ccy in MINOR_UNITS:
        return MINOR_UNITS[ccy]
    # Outside text that is shown on the page, so anything but a currency code counts as not stated.
    return (ccy.upper(), 1) if isinstance(ccy, str) and re.fullmatch(r"[A-Za-z]{3}", ccy) else ("", 1)


def currencies(info: dict) -> tuple[str, int, str, int]:
    """(price currency, divisor, reporting currency, divisor). Reporting currency defaults to the price currency."""
    ccy, div = major_currency(info.get("currency") or "")
    fin, fin_div = major_currency(info.get("financialCurrency") or "")
    return ccy, div, fin or ccy, fin_div


def quote_ttl(market: Market, now: datetime, open_ttl_s: int, quoted_at: float | None = None) -> float:
    """Seconds a price stays fresh: short in market hours, else until the next open.

    A quote from before the last close (`quoted_at`, epoch seconds) is delayed or an old trade,
    so it stays fresh only briefly. Public holidays are not modelled, so prices are refetched then.
    """
    tz = ZoneInfo(market.tz)
    local = now.astimezone(tz)
    opens, closes = (time.fromisoformat(h) for h in market.hours)
    if local.weekday() < 5 and opens <= local.time() < closes:
        return open_ttl_s
    closed = local.date() if local.weekday() < 5 and local.time() >= closes else local.date() - timedelta(days=1)
    while closed.weekday() >= 5:
        closed -= timedelta(days=1)
    if quoted_at is not None and quoted_at < datetime.combine(closed, closes, tzinfo=tz).timestamp():
        return open_ttl_s
    day = local.date()
    if local.weekday() >= 5 or local.time() >= closes:
        day += timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    next_open = datetime.combine(day, opens, tzinfo=tz)
    return max(open_ttl_s, next_open.timestamp() - now.timestamp())
