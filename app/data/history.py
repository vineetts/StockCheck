"""Daily price, dividend and split history plus FX history (SPEC §19.2), from Yahoo via yfinance.

Yahoo's unadjusted `Close` is split-adjusted (not dividend-adjusted), and its dividends are per
current share. The performance engine therefore converts trade units to split-adjusted units, so
holdings are valued consistently across splits. Minor-unit quotes (GBp etc.) are converted to
major units here, closes and dividends alike.
"""
from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

from app.data import registry
from app.data.cache import Cache
from app.data.fx import normalise_currency
from app.data.provenance import finite, now_iso

URL = "https://finance.yahoo.com/quote/{symbol}/history"


@dataclass
class PriceHistory:
    symbol: str
    currency: str = ""
    dates: list[str] = field(default_factory=list)
    close: list[float] = field(default_factory=list)
    dividends: dict[str, float] = field(default_factory=dict)  # ex-date -> per share (split-adjusted)
    splits: dict[str, float] = field(default_factory=dict)  # date -> ratio (2.0 = 2-for-1)
    fetched_at: str | None = None
    url: str | None = None
    error: str | None = None
    stale: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.close)


@dataclass
class Profile:
    symbol: str
    name: str = ""
    sector: str = ""
    industry: str = ""
    quote_type: str = ""
    currency: str = ""
    beta: float | None = None
    market_key: str = ""
    error: str | None = None


@dataclass
class MarketHistory:
    """Everything the performance engine needs, fetched once per symbol set."""
    histories: dict[str, PriceHistory]
    fx: dict[str, PriceHistory]  # currency -> history of currency→base rate
    profiles: dict[str, Profile]
    base: str
    fetched_at: str
    start: str


def _frame_to_history(symbol: str, df, divisor: int) -> dict:
    out = {"dates": [], "close": [], "dividends": {}, "splits": {}}
    if df is None or getattr(df, "empty", True):
        return out
    for idx, row in df.iterrows():
        d = idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10]
        c = finite(row.get("Close"))
        if c is not None and c > 0:
            out["dates"].append(d)
            out["close"].append(c / divisor)
        dv = finite(row.get("Dividends")) if "Dividends" in row else None
        if dv:
            out["dividends"][d] = dv / divisor
        sp = finite(row.get("Stock Splits")) if "Stock Splits" in row else None
        if sp and sp > 0 and sp != 1:
            out["splits"][d] = sp
    return out


class HistorySource:
    def __init__(self, cache: Cache, cfg: dict, ticker_factory: Callable | None = None, offline: bool = False):
        from app.data.yahoo import _default_ticker_factory
        self.cache = cache
        self.cfg = cfg
        self.ticker = ticker_factory or _default_ticker_factory
        self.offline = offline
        self.ttl = cfg["performance"]["history_ttl_s"]

    def profile(self, symbol: str) -> Profile:
        try:
            res = self.cache.get_or_fetch(
                f"yahoo:profile:{symbol}", self.cfg["data"]["cache_ttl_s"]["profile"],
                lambda: {k: v for k, v in (self.ticker(symbol).info or {}).items()
                         if isinstance(v, (str, int, float, bool, type(None)))}, offline=self.offline)
            info = res.payload
        except Exception as e:
            return Profile(symbol, market_key=registry.market_for_symbol(symbol).key, error=f"{type(e).__name__}: {e}")
        ccy, _ = normalise_currency(info.get("currency"))
        return Profile(symbol, info.get("longName") or info.get("shortName") or symbol, info.get("sector") or "",
                       info.get("industry") or "", info.get("quoteType") or "", ccy, finite(info.get("beta")),
                       registry.market_for_symbol(symbol).key,
                       None if info else "no profile from Yahoo")

    def history(self, symbol: str, start: str, currency_hint: str | None = None) -> PriceHistory:
        raw_ccy = currency_hint
        _, divisor = normalise_currency(raw_ccy)

        def fetch():
            df = self.ticker(symbol).history(start=start, auto_adjust=False, actions=True)
            return _frame_to_history(symbol, df, divisor)
        try:
            res = self.cache.get_or_fetch(f"yahoo:dailyhist:{symbol}:{start}", self.ttl, fetch, offline=self.offline)
        except Exception as e:
            return PriceHistory(symbol, error=f"{type(e).__name__}: {e}", url=URL.format(symbol=symbol))
        p = res.payload
        ccy, _ = normalise_currency(raw_ccy)
        h = PriceHistory(symbol, ccy, p["dates"], p["close"], p["dividends"], p["splits"], res.fetched_at,
                         URL.format(symbol=symbol), stale=res.stale)
        if not h.close:
            h.error = "no price history from Yahoo (ticker wrong, delisted, or before listing)"
        return h

    def fx_history(self, ccy: str, base: str, start: str) -> PriceHistory:
        if ccy == base:
            return PriceHistory(f"{ccy}{base}", base, [start], [1.0], fetched_at=now_iso())
        pair = f"{ccy}{base}=X"
        h = self.history(pair, start)
        h.currency = base
        if not h.ok:
            h.error = h.error or f"no {ccy}/{base} history"
        return h

    def fetch_all(self, symbols: list[str], start: str, base: str, progress=None) -> MarketHistory:
        progress = progress or (lambda f, m: None)
        start_d = (dt.date.fromisoformat(start) - dt.timedelta(days=10)).isoformat()  # a close before day one
        workers = self.cfg["data"]["max_parallel_fetches"]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            profiles = dict(zip(symbols, pool.map(self.profile, symbols)))
            progress(0.3, f"Profiles for {len(symbols)} holdings")

            def hist(sym):
                return self.history(sym, start_d, self._quote_currency_raw(sym))
            histories = dict(zip(symbols, pool.map(hist, symbols)))
            progress(0.7, "Price history fetched")
            ccys = sorted({h.currency or profiles[s].currency or registry.market_for_symbol(s).currency
                           for s, h in histories.items()})
            fx = dict(zip(ccys, pool.map(lambda c: self.fx_history(c, base, start_d), ccys)))
        progress(0.95, "FX history fetched")
        for s, h in histories.items():
            if not h.currency:
                h.currency = profiles[s].currency or registry.market_for_symbol(s).currency
        return MarketHistory(histories, fx, profiles, base, now_iso(), start_d)

    def _quote_currency_raw(self, symbol: str) -> str | None:
        cached = self.cache.get(f"yahoo:profile:{symbol}")
        if cached and isinstance(cached.payload, dict):
            return cached.payload.get("currency")
        return registry.market_for_symbol(symbol).currency
