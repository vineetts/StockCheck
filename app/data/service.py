"""Fetch, cache, normalise and reconcile one company and its peers (SPEC §5)."""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from app.config import config
from app.core.sector import is_bank_or_insurer
from app.data.cache import Cache, Cached, plain_error
from app.data.company import PRICE_SOURCE, Company, SourceStatus, balance_sheet_shares, build_company, build_series
from app.data.edgar import EdgarClient
from app.data.provenance import Figure, calc, missing, number
from app.data.reconcile import reconcile
from app.data.registry import currencies, major_currency, market_of, quote_ttl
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
        market, now, short = market_of(symbol, self.cfg), self._now(), self.cfg["data"]["quote_ttl_s"]

        def ttl(info):
            return quote_ttl(market, now, short, number(info.get("regularMarketTime")))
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
        try:
            info_c = record(PRICE_SOURCE, self._info(symbol, force))
        except NotFound:
            raise
        except Exception as exc:
            raise RuntimeError(f"{self.provider.name}: {plain_error(exc)}.") from exc
        info = info_c.payload
        ccy, _, fin, _ = currencies(info)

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
                    sources.append(SourceStatus("SEC EDGAR", "not set up", detail="US figures were not cross-checked, because SEC_USER_AGENT is not set in .env"))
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
                    sources.append(SourceStatus(name, "failed", detail=plain_error(exc)))

        progress("Normalising and reconciling")
        stm, fwd = got["Statements"], got["Analyst estimates"]
        fx = got.get(f"{fin}/{ccy} exchange rate")
        c = build_company(symbol, market.key, info, stm.payload if stm else EMPTY_STATEMENTS,
                          fwd.payload if fwd else {}, fx.payload if fx else None,
                          source=self.provider.name, url=self.provider.url, info_at=iso(info_c.fetched_at),
                          statements_at=iso(stm.fetched_at) if stm else "")
        if not major_currency(info.get("financialCurrency"))[0]:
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
            ccy, _, fin, _ = currencies(got.payload)
            if not ccy:
                return Peer(symbol, symbol, {}, missing("no price currency"), "the source did not say which currency its price is in")
            rate = 1.0 if ccy == fin else self._fx(fin, ccy).payload["rate"]
            try:
                statements = self._statements(symbol, got.payload).payload
            except Exception:           # only price / book needs them
                statements = EMPTY_STATEMENTS
            return peer_from_info(symbol, got.payload, statements, rate, self.provider, iso(got.fetched_at))
        except NotFound:
            return Peer(symbol, symbol, {}, missing("not found"), "not found")
        except Exception as exc:
            return Peer(symbol, symbol, {}, missing("fetch failed"), plain_error(exc))


def _split(info: dict) -> tuple[str, float] | None:
    """(date, new shares per old share) of the latest split, from Yahoo's '10:1' form."""
    try:
        new, old = (float(x) for x in info["lastSplitFactor"].split(":"))
        return iso(info["lastSplitDate"])[:10], new / old
    except (KeyError, ValueError, AttributeError, ZeroDivisionError):
        return None


def peer_from_info(symbol: str, info: dict, statements: dict, rate: float, provider: Provider, fetched_at: str) -> Peer:
    """Peer multiples from raw figures, so a peer reporting in another currency is handled the same way.

    `rate` converts the peer's reporting currency to its price currency. Yahoo's own ratio
    fields are not used where they could mix the two. Book value comes from the balance sheet,
    because Yahoo's bookValue is per share of another class, or in another currency, for some companies.
    """
    ccy, div, fin, fin_div = currencies(info)
    note = f"{fin} to {ccy} at {rate:.6g}" if fin != ccy else ""
    base = dict(source=provider.name, fetched_at=fetched_at, url=provider.url(symbol, "key-statistics"))

    def raw(*keys, scale=1.0, fx="") -> Figure:
        for key in keys:
            v = number(info.get(key))
            if v is not None:
                return Figure(v * scale, field=key, fx=fx, **base)
        return missing(f"{provider.name} did not report {keys[0]}")

    def money(key):
        return raw(key, scale=rate / fin_div, fx=note)

    def product(a: Figure, b: Figure, formula, names) -> Figure:
        return calc(a.value * b.value if a.ok and b.ok else None, formula, dict(zip(names, (a, b))))

    def ratio(top: Figure, bottom: Figure, a: str, b: str) -> Figure:
        ok = top.ok and bottom.ok and bottom.value > 0
        return calc(top.value / bottom.value if ok else None, f"{a} / {b}", {a: top, b: bottom},
                    reason=f"{b} is zero or negative" if top.ok and bottom.ok and not ok else "")

    price = raw("currentPrice", "regularMarketPrice", scale=1 / div, fx=f"divided by {div}" if div != 1 else "")
    shares = raw("impliedSharesOutstanding", "sharesOutstanding")
    if not shares.ok:
        shares = balance_sheet_shares(statements, provider.name, fetched_at, provider.url(symbol, "balance-sheet"))
    cap = product(price, shares, "price x shares outstanding", ("price", "shares outstanding"))
    gm = raw("grossMargins")
    revenue, debt, cash = money("totalRevenue"), money("totalDebt"), money("totalCash")
    gross = product(revenue, gm, "revenue x gross margin", ("revenue", "gross margin"))
    ev = calc(cap.value + debt.value - cash.value if cap.ok and debt.ok and cash.ok else None,
              "market cap + debt - cash", {"market cap": cap, "debt": debt, "cash": cash})
    series = build_series({"balance": statements.get("balance", {})}, source=provider.name,
                          urls={"balance": provider.url(symbol, "balance-sheet")}, fetched_at=fetched_at,
                          rate=rate, fx_note=note, fin_div=fin_div)
    equity = next(iter(series["equity"].values()), missing("no equity in the balance sheet"))
    fwd_eps = raw("forwardEps") if fin == ccy and div == 1 else missing("the currency of the consensus EPS is not stated")
    multiples = {
        "pe": ratio(cap, money("netIncomeToCommon"), "market cap", "trailing net income"),
        "fwd_pe": ratio(price, fwd_eps, "price", "consensus forward EPS"),
        "pfcf": ratio(cap, money("freeCashflow"), "market cap", "trailing free cash flow"),
        "ev_ebitda": ratio(ev, money("ebitda"), "enterprise value", "trailing EBITDA"),
        "ps": ratio(cap, revenue, "market cap", "trailing revenue"),
        "pgp": ratio(cap, gross, "market cap", "trailing gross profit"),
        "pb": ratio(cap, equity, "market cap", "equity in the latest annual balance sheet"),
    }
    gm = gm if gm.ok and gm.value else missing("gross margin not reported")
    return Peer(symbol, info.get("longName") or info.get("shortName") or symbol, multiples, gm)
