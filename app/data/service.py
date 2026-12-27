"""Fetch, cache, normalise and reconcile one company and its peers (SPEC §5)."""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from app.config import config
from app.core.sector import is_bank_or_insurer
from app.data.cache import Cache, Cached
from app.data.company import Company, SourceStatus, build_company, fin_currency_of
from app.data.edgar import EdgarClient
from app.data.provenance import Figure, missing, number
from app.data.reconcile import reconcile
from app.data.registry import major_currency, market_of, quote_ttl
from app.data.yahoo import NotFound, Provider, YahooProvider, iso

EMPTY_STATEMENTS = {"income": {}, "balance": {}, "cashflow": {}}


@dataclass
class Peer:
    symbol: str
    name: str
    multiples: dict[str, Figure]
    gross_margin: Figure
    error: str = ""

    def to_dict(self) -> dict:
        return {"symbol": self.symbol, "name": self.name, "error": self.error,
                "gross_margin": self.gross_margin.to_dict(),
                "multiples": {k: f.to_dict() for k, f in self.multiples.items()}}

    @classmethod
    def from_dict(cls, d: dict) -> "Peer":
        return cls(d["symbol"], d["name"], {k: Figure.from_dict(f) for k, f in d["multiples"].items()},
                   Figure.from_dict(d["gross_margin"]), d["error"])


class DataService:
    def __init__(self, cache: Cache, provider: Provider | None = None, edgar: EdgarClient | None = None,
                 cfg: dict | None = None):
        self.cfg = cfg or config()
        d = self.cfg["data"]
        self.cache = cache
        self.provider = provider or YahooProvider(d["fetch_attempts"], d["fetch_backoff_s"])
        if edgar is None and os.environ.get("SEC_USER_AGENT"):
            edgar = EdgarClient(os.environ["SEC_USER_AGENT"], attempts=d["fetch_attempts"], backoff_s=d["fetch_backoff_s"])
        self.edgar = edgar

    # ------------------------------------------------------------ cached pieces
    def _now(self) -> datetime:
        return datetime.fromtimestamp(self.cache.clock(), timezone.utc)

    def _info(self, symbol: str, force: bool = False) -> Cached:
        ttl = quote_ttl(market_of(symbol, self.cfg), self._now(), self.cfg["data"]["quote_ttl_s"])
        return self.cache.fetch(f"info:{symbol}", ttl, lambda: self.provider.info(symbol), force=force)

    def _fx(self, src: str, dst: str) -> Cached:
        return self.cache.fetch(f"fx:{src}{dst}", self.cfg["data"]["quote_ttl_s"], lambda: self.provider.fx(src, dst))

    def _statements(self, symbol: str, info: dict) -> Cached:
        newest_known = iso(info.get("lastFiscalYearEnd"))[:10]

        def current(payload):       # a newer fiscal year than the cached one expires the entry
            periods = [p for rows in payload.values() for row in rows.values() for p in row]
            return not newest_known or not periods or max(periods)[:7] >= newest_known[:7]
        return self.cache.fetch(f"statements:{symbol}", self.cfg["data"]["statements_ttl_s"],
                                lambda: self.provider.statements(symbol), still_good=current)

    def _edgar(self, symbol: str) -> Cached | None:
        ttl = self.cfg["data"]["edgar_ttl_s"]
        ciks = self.cache.fetch("edgar:tickers", ttl, self.edgar.ticker_map).payload
        cik = ciks.get(symbol.upper())
        return self.cache.fetch(f"edgar:{cik}", ttl, lambda: self.edgar.facts(cik)) if cik else None

    def search(self, text: str) -> list[dict]:
        return self.cache.fetch(f"search:{text.strip().lower()}", self.cfg["data"]["search_ttl_s"],
                                lambda: self.provider.search(text)).payload

    # ------------------------------------------------------------ company
    def company(self, symbol: str, progress: Callable[[str], None] = lambda text: None,
                force: bool = False) -> Company:
        market = market_of(symbol, self.cfg)
        sources: list[SourceStatus] = []

        def record(name: str, got: Cached):
            sources.append(SourceStatus(name, got.status, iso(got.fetched_at), got.error))
            return got

        progress("Fetching price and profile")
        info_c = record("Price and profile", self._info(symbol, force))
        info = info_c.payload
        ccy, fin = fin_currency_of(info)

        progress("Fetching statements, estimates and cross-checks")
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = {
                "Statements": pool.submit(self._statements, symbol, info),
                "Analyst estimates": pool.submit(
                    self.cache.fetch, f"forward:{symbol}", self.cfg["data"]["estimates_ttl_s"],
                    lambda: self.provider.forward_eps(symbol)),
            }
            if ccy and fin and ccy != fin:
                jobs[f"{fin}/{ccy} exchange rate"] = pool.submit(self._fx, fin, ccy)
            if not market.suffix:
                if self.edgar:
                    jobs["SEC EDGAR"] = pool.submit(self._edgar, symbol)
                else:
                    sources.append(SourceStatus("SEC EDGAR", "skipped", detail="SEC_USER_AGENT is not set in .env"))
            got: dict[str, Cached | None] = {}
            for name, job in jobs.items():
                try:
                    got[name] = job.result()
                    if got[name]:
                        record(name, got[name])
                    else:
                        sources.append(SourceStatus(name, "skipped", detail="not an SEC filer"))
                except Exception as exc:            # one source failing must not stop the rest
                    got[name] = None
                    sources.append(SourceStatus(name, "failed", detail=f"{type(exc).__name__}: {exc}"))

        progress("Normalising and reconciling")
        stm, fwd = got["Statements"], got["Analyst estimates"]
        fx = got.get(f"{fin}/{ccy} exchange rate")
        c = build_company(symbol, market.key, info, stm.payload if stm else EMPTY_STATEMENTS,
                          fwd.payload if fwd else {}, fx.payload if fx else None,
                          source=self.provider.name, url=self.provider.url, info_at=iso(info_c.fetched_at),
                          statements_at=iso(stm.fetched_at) if stm else "")
        if not info.get("financialCurrency"):
            sources.append(SourceStatus("Reporting currency", "assumed",
                                        detail=f"not stated by the source, taken as the price currency ({ccy})"))
        c.sources = sources
        edgar = got.get("SEC EDGAR")
        if edgar:
            # Banks and insurers tag total revenue in too many ways for a like-for-like check.
            skip = ("revenue", "debt") if is_bank_or_insurer(c.industry, self.cfg) else ()
            reconcile(c, edgar.payload, self.cfg, self._now().date(), _split(info), iso(edgar.fetched_at), skip)
        return c

    # ------------------------------------------------------------ peers
    def peers(self, symbols: list[str], progress: Callable[[str], None] = lambda text: None) -> list[Peer]:
        if not symbols:
            return []
        progress(f"Fetching {len(symbols)} peers")
        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(self._peer, symbols))

    def _peer(self, symbol: str) -> Peer:
        try:
            got = self._info(symbol)
            ccy, fin = fin_currency_of(got.payload)
            rate = 1.0 if ccy == fin else self._fx(fin, ccy).payload["rate"]
            return peer_from_info(symbol, got.payload, rate, self.provider, iso(got.fetched_at))
        except NotFound:
            return Peer(symbol, symbol, {}, missing("not found"), "not found")
        except Exception as exc:
            return Peer(symbol, symbol, {}, missing("fetch failed"), f"{type(exc).__name__}: {exc}")


def _split(info: dict) -> tuple[str, float] | None:
    """(date, new shares per old share) of the latest split, from Yahoo's '10:1' form."""
    try:
        new, old = (float(x) for x in info["lastSplitFactor"].split(":"))
        return iso(info["lastSplitDate"])[:10], new / old
    except (KeyError, ValueError, AttributeError, ZeroDivisionError):
        return None


def peer_from_info(symbol: str, info: dict, rate: float, provider: Provider, fetched_at: str) -> Peer:
    """Peer multiples from raw figures, so a peer reporting in another currency is handled the same way.

    `rate` converts the peer's reporting currency to its price currency. Yahoo's own ratio
    fields are not used where they could mix the two.
    """
    ccy, div = major_currency(info.get("currency") or "")
    fin_raw = info.get("financialCurrency") or ccy
    fin, fin_div = major_currency(fin_raw)
    get = lambda key: number(info.get(key))
    price = get("currentPrice") or get("regularMarketPrice")
    price = price / div if price else None
    shares = get("impliedSharesOutstanding") or get("sharesOutstanding")
    cap = price * shares if price and shares else None
    fx = rate / fin_div

    def money(key):
        return get(key) * fx if get(key) is not None else None

    def fig(top, bottom, formula):
        ok = top is not None and bottom is not None and bottom > 0
        return (Figure(top / bottom, source=provider.name, formula=formula, fetched_at=fetched_at,
                       url=provider.url(symbol, "key-statistics"),
                       fx=f"{fin} to {ccy} at {rate:.6g}" if fin != ccy else "") if ok
                else missing(f"{formula} is not available or not positive"))

    revenue, debt, cash = money("totalRevenue"), money("totalDebt"), money("totalCash")
    gm = get("grossMargins")
    gross = revenue * gm if revenue is not None and gm else None
    ev = cap + debt - cash if None not in (cap, debt, cash) else None
    fcf = money("freeCashflow")
    fwd_eps = get("forwardEps") if fin == ccy and div == 1 else None
    multiples = {
        "pe": fig(cap, money("netIncomeToCommon"), "market cap / trailing net income"),
        "fwd_pe": fig(price, fwd_eps, "price / consensus forward EPS"),
        "pfcf": fig(cap, fcf, "market cap / trailing free cash flow"),
        "ev_ebitda": fig(ev, money("ebitda"), "enterprise value / trailing EBITDA"),
        "ps": fig(cap, revenue, "market cap / trailing revenue"),
        "pgp": fig(cap, gross, "market cap / trailing gross profit"),
        "pb": fig(price, money("bookValue"), "price / book value per share"),
    }
    margin = (Figure(gm, source=provider.name, field="grossMargins", fetched_at=fetched_at, url=provider.url(symbol))
              if gm else missing("gross margin not reported"))
    return Peer(symbol, info.get("longName") or info.get("shortName") or symbol, multiples, margin)
