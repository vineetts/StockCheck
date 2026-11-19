"""Currency normalisation and FX rates (SPEC §5.2)."""
from __future__ import annotations

from typing import Callable

from app.data.provenance import finite

# Minor-unit quote currencies -> (major currency, divisor)
MINOR_UNITS = {"GBp": ("GBP", 100), "GBX": ("GBP", 100), "ZAc": ("ZAR", 100), "ZAC": ("ZAR", 100),
               "ILA": ("ILS", 100), "ILa": ("ILS", 100)}


def normalise_currency(ccy: str | None) -> tuple[str, int]:
    """Return (major currency, divisor): 'GBp' -> ('GBP', 100)."""
    if not ccy:
        return "", 1
    if ccy in MINOR_UNITS:
        return MINOR_UNITS[ccy]
    return ccy.upper(), 1


def fetch_fx_rate(src: str, dst: str, ticker_factory: Callable) -> float:
    """Rate converting 1 unit of `src` into `dst`, from Yahoo's `{src}{dst}=X` pair."""
    if not src or not dst or src == dst:
        return 1.0
    t = ticker_factory(f"{src}{dst}=X")
    rate = None
    try:
        rate = finite(t.fast_info["last_price"])
    except Exception:
        rate = None
    if not rate:
        hist = t.history(period="5d")
        if hist is not None and not getattr(hist, "empty", True):
            rate = finite(hist["Close"].iloc[-1])
    if not rate or rate <= 0:
        raise ValueError(f"no {src}/{dst} exchange rate available")
    return rate
