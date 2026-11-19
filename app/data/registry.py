"""Market registry (SPEC §4.1). Adding a market = adding an entry here.

Risk-free rates are approximate starting values: the UI asks the user to check the current
10-year government bond yield.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Market:
    key: str
    name: str
    suffix: str  # Yahoo suffix, "" for US
    currency: str
    rf: float
    erp: float
    terminal_growth: float
    tax_rate: float
    cadence: str  # reporting cadence
    report_source: str
    analysis: str  # "required" | "enabled"
    discovery_default: bool
    emerging: bool
    timezone: str
    open_time: str  # local "HH:MM"
    close_time: str
    main_index: str | None
    example: str
    region: str


def _eu(key, name, suffix, ccy, tz, example, rf=0.027, tg=0.020, tax=0.25, open_t="09:00",
        close_t="17:30", index=None):
    return Market(key, name, suffix, ccy, rf, 0.055, tg, tax, "half-yearly",
                  "filings.xbrl.org (extension), else upload", "enabled", False, False, tz,
                  open_t, close_t, index, example, "Europe")


MARKETS: dict[str, Market] = {m.key: m for m in [
    Market("AU", "Australia (ASX)", ".AX", "AUD", 0.044, 0.055, 0.025, 0.30, "half-yearly",
           "ASX best-effort fetch, else upload", "required", True, False, "Australia/Sydney",
           "10:00", "16:00", "^AXJO", "BHP", "Australia"),
    Market("US", "United States (NYSE / Nasdaq)", "", "USD", 0.042, 0.050, 0.025, 0.21, "quarterly",
           "SEC EDGAR", "required", True, False, "America/New_York", "09:30", "16:00", "^GSPC",
           "AAPL", "United States"),
    Market("IN-NSE", "India (NSE)", ".NS", "INR", 0.065, 0.070, 0.045, 0.25, "quarterly", "Upload",
           "enabled", False, True, "Asia/Kolkata", "09:15", "15:30", "^NSEI", "RELIANCE", "India"),
    Market("IN-BSE", "India (BSE)", ".BO", "INR", 0.065, 0.070, 0.045, 0.25, "quarterly", "Upload",
           "enabled", False, True, "Asia/Kolkata", "09:15", "15:30", "^BSESN", "500325", "India"),
    Market("JP", "Japan (Tokyo)", ".T", "JPY", 0.018, 0.055, 0.010, 0.30, "quarterly",
           "EDINET (extension), else upload", "enabled", False, False, "Asia/Tokyo", "09:00",
           "15:30", "^N225", "7203", "Japan"),
    _eu("UK", "UK (London)", ".L", "GBP", "Europe/London", "SHEL", rf=0.045, open_t="08:00",
        close_t="16:30", index="^FTSE"),
    _eu("DE", "Germany (Xetra)", ".DE", "EUR", "Europe/Berlin", "SAP", index="^GDAXI"),
    _eu("FR", "France (Paris)", ".PA", "EUR", "Europe/Paris", "MC", index="^FCHI"),
    _eu("NL", "Netherlands (Amsterdam)", ".AS", "EUR", "Europe/Amsterdam", "ASML", index="^AEX"),
    _eu("CH", "Switzerland (SIX)", ".SW", "CHF", "Europe/Zurich", "NESN", rf=0.005, tg=0.015,
        tax=0.20, index="^SSMI"),
    _eu("IT", "Italy (Milan)", ".MI", "EUR", "Europe/Rome", "ENI", index="FTSEMIB.MI"),
    _eu("ES", "Spain (Madrid)", ".MC", "EUR", "Europe/Madrid", "ITX", index="^IBEX"),
    _eu("SE", "Sweden (Stockholm)", ".ST", "SEK", "Europe/Stockholm", "VOLV-B", rf=0.025, tax=0.21),
    _eu("DK", "Denmark (Copenhagen)", ".CO", "DKK", "Europe/Copenhagen", "NOVO-B", rf=0.024,
        tax=0.22),
    _eu("NO", "Norway (Oslo)", ".OL", "NOK", "Europe/Oslo", "EQNR", rf=0.040, tax=0.22, close_t="16:20"),
    _eu("FI", "Finland (Helsinki)", ".HE", "EUR", "Europe/Helsinki", "NOKIA", open_t="10:00",
        close_t="18:30"),
    _eu("BE", "Belgium (Brussels)", ".BR", "EUR", "Europe/Brussels", "ABI"),
]}

_BY_SUFFIX = sorted(((m.suffix, m) for m in MARKETS.values() if m.suffix),
                    key=lambda p: len(p[0]), reverse=True)


def market_for_symbol(symbol: str) -> Market:
    s = symbol.upper()
    for sfx, m in _BY_SUFFIX:
        if s.endswith(sfx.upper()):
            return m
    return MARKETS["US"]


def has_known_suffix(symbol: str) -> bool:
    s = symbol.upper()
    return any(s.endswith(sfx.upper()) for sfx, _ in _BY_SUFFIX)


def _hm(s: str) -> dt.time:
    h, m = s.split(":")
    return dt.time(int(h), int(m))


def is_open(market: Market, now: dt.datetime | None = None) -> bool:
    """Weekday trading hours in local time. Public holidays are not modelled (DECISIONS.md D-03)."""
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(ZoneInfo(market.timezone))
    if now.weekday() >= 5:
        return False
    return _hm(market.open_time) <= now.time() < _hm(market.close_time)


def seconds_until_open(market: Market, now: dt.datetime | None = None) -> int:
    tz = ZoneInfo(market.timezone)
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(tz)
    day = now.date()
    for _ in range(8):
        candidate = dt.datetime.combine(day, _hm(market.open_time), tzinfo=tz)
        if candidate.weekday() < 5 and candidate > now:
            return int((candidate - now).total_seconds())
        day += dt.timedelta(days=1)
    return 24 * 3600  # pragma: no cover


def price_ttl(market: Market, open_ttl_s: int, now: dt.datetime | None = None) -> int:
    """§5.3: 15 minutes during market hours, else until the next open."""
    if is_open(market, now):
        return open_ttl_s
    return max(open_ttl_s, seconds_until_open(market, now))
