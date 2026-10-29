"""Yahoo Finance adapter via yfinance (unofficial; isolated behind MarketDataSource).

Raw pieces (info, statements, price history, FX) are fetched in parallel, cached separately with
their own TTLs, then normalised into a `CompanyData` with provenance on every figure.
"""
from __future__ import annotations

import datetime as dt
import math
from concurrent.futures import ThreadPoolExecutor
from statistics import pstdev
from typing import Callable

from app.data import registry
from app.data.cache import Cache, CacheResult
from app.data.company import STATEMENT_ROWS, CompanyData, PeerData, SourceStatus, derive_fcf
from app.data.fx import fetch_fx_rate, normalise_currency
from app.data.provenance import YAHOO, Figure, calc, fig, finite, na

QUOTE_URL = "https://finance.yahoo.com/quote/{symbol}"
STATEMENT_URL = "https://finance.yahoo.com/quote/{symbol}/financials"


def _default_ticker_factory(symbol: str):
    import yfinance as yf
    return yf.Ticker(symbol)


def _default_search(query: str) -> list[dict]:
    import yfinance as yf
    res = yf.Search(query, max_results=8, news_count=0, lists_count=0, raise_errors=False)
    return [{"symbol": q.get("symbol"), "name": q.get("longname") or q.get("shortname") or "",
             "exchange": q.get("exchange") or "", "type": q.get("quoteType") or ""}
            for q in (res.quotes or []) if q.get("symbol")]


def _frame_to_dict(df) -> dict:
    """DataFrame (rows = labels, columns = period-end timestamps) -> {label: {iso_date: value}}."""
    if df is None or getattr(df, "empty", True):
        return {}
    out: dict[str, dict[str, float]] = {}
    for label, row in df.iterrows():
        vals = {}
        for col, v in row.items():
            fv = finite(v)
            if fv is None:
                continue
            date = col.date().isoformat() if hasattr(col, "date") else str(col)
            vals[date] = fv
        if vals:
            out[str(label)] = vals
    return out


def _history_to_dict(hist) -> dict:
    if hist is None or getattr(hist, "empty", True):
        return {"dates": [], "close": []}
    closes = hist["Close"]
    dates, vals = [], []
    for idx, v in closes.items():
        fv = finite(v)
        if fv is not None:
            dates.append(idx.date().isoformat() if hasattr(idx, "date") else str(idx))
            vals.append(fv)
    return {"dates": dates, "close": vals}


class YahooSource:
    """MarketDataSource backed by yfinance with a SQLite cache."""

    def __init__(self, cache: Cache, cfg: dict, ticker_factory: Callable | None = None,
                 search_fn: Callable[[str], list[dict]] | None = None, offline: bool = False,
                 clock: Callable[[], dt.datetime] | None = None):
        self.cache = cache
        self.cfg = cfg
        self.ticker = ticker_factory or _default_ticker_factory
        self._search = search_fn or _default_search
        self.offline = offline
        self.clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self.ttl = cfg["data"]["cache_ttl_s"]

    # ------------------------------------------------------------------ raw fetchers
    def _info(self, symbol: str) -> CacheResult:
        market = registry.market_for_symbol(symbol)
        ttl = registry.price_ttl(market, self.ttl["price_open"], self.clock())

        def fetch():
            info = self.ticker(symbol).info or {}
            if not isinstance(info, dict):
                info = {}
            return {k: v for k, v in info.items() if isinstance(v, (str, int, float, bool, type(None)))}

        return self.cache.get_or_fetch(f"yahoo:info:{symbol}", ttl, fetch, offline=self.offline)

    def _statements(self, symbol: str, last_fy_end: str | None) -> CacheResult:
        def fetch():
            t = self.ticker(symbol)
            return {"income": _frame_to_dict(t.income_stmt), "cashflow": _frame_to_dict(t.cashflow),
                    "balance": _frame_to_dict(t.balance_sheet)}

        def still_current(c: CacheResult) -> bool:
            # §5.3: statements are refreshed early when Yahoo reports a newer fiscal year end.
            if not last_fy_end:
                return True
            periods = [d for stmt in c.payload.values() for row in stmt.values() for d in row]
            return bool(periods) and max(periods) >= last_fy_end

        return self.cache.get_or_fetch(f"yahoo:statements:{symbol}", self.ttl["statements"], fetch,
                                       offline=self.offline, is_valid=still_current)

    def _history(self, symbol: str) -> CacheResult:
        market = registry.market_for_symbol(symbol)
        ttl = registry.price_ttl(market, self.ttl["price_open"], self.clock())
        period = self.cfg["data"]["history_period"]
        return self.cache.get_or_fetch(
            f"yahoo:history:{symbol}:{period}", ttl,
            lambda: _history_to_dict(self.ticker(symbol).history(period=period, auto_adjust=True)),
            offline=self.offline)

    def _fx(self, src: str, dst: str) -> CacheResult:
        market = registry.MARKETS["US"]  # FX trades around the clock on weekdays
        ttl = registry.price_ttl(market, self.ttl["price_open"], self.clock())
        return self.cache.get_or_fetch(f"yahoo:fx:{src}{dst}", ttl,
                                       lambda: fetch_fx_rate(src, dst, self.ticker),
                                       offline=self.offline)

    @staticmethod
    def _status(name: str, res: CacheResult | None, err: Exception | None = None, url: str | None = None):
        if res is None:
            return SourceStatus(name, ok=False, error=f"{type(err).__name__}: {err}" if err else "failed",
                                url=url)
        return SourceStatus(name, ok=True, fetched_at=res.fetched_at, ttl_s=res.ttl_s,
                            from_cache=res.from_cache, stale=res.stale, error=res.error, url=url)

    # ------------------------------------------------------------------ public API
    def search(self, query: str) -> list[dict]:
        key = f"yahoo:search:{query.strip().lower()}"
        return self.cache.get_or_fetch(key, self.ttl["search"], lambda: self._search(query),
                                       offline=self.offline).payload

    def company(self, symbol: str) -> CompanyData:
        workers = self.cfg["data"]["max_parallel_fetches"]
        statuses: list[SourceStatus] = []
        url = QUOTE_URL.format(symbol=symbol)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            f_info = pool.submit(self._info, symbol)
            f_hist = pool.submit(self._history, symbol)
            try:
                info_res = f_info.result()
                info = info_res.payload
                statuses.append(self._status("Yahoo quote and profile", info_res, url=url))
            except Exception as e:
                info_res, info = None, {}
                statuses.append(self._status("Yahoo quote and profile", None, e, url))
            last_fy = None
            if finite(info.get("lastFiscalYearEnd")):
                last_fy = dt.datetime.fromtimestamp(info["lastFiscalYearEnd"], dt.timezone.utc).date().isoformat()
            quote_ccy, div = normalise_currency(info.get("currency"))
            fin_ccy, fin_div = normalise_currency(info.get("financialCurrency") or info.get("currency"))
            f_stmt = pool.submit(self._statements, symbol, last_fy)
            f_fx = pool.submit(self._fx, fin_ccy, quote_ccy) if fin_ccy and quote_ccy and fin_ccy != quote_ccy else None
            try:
                stmt_res = f_stmt.result()
                statuses.append(self._status("Yahoo financial statements", stmt_res,
                                             url=STATEMENT_URL.format(symbol=symbol)))
                stmts = stmt_res.payload
            except Exception as e:
                stmt_res, stmts = None, {}
                statuses.append(self._status("Yahoo financial statements", None, e,
                                             STATEMENT_URL.format(symbol=symbol)))
            try:
                hist_res = f_hist.result()
                statuses.append(self._status("Yahoo price history", hist_res, url=url))
                hist = hist_res.payload
            except Exception as e:
                hist_res, hist = None, {"dates": [], "close": []}
                statuses.append(self._status("Yahoo price history", None, e, url))
            fx_res, fx_err = None, None
            if f_fx is not None:
                try:
                    fx_res = f_fx.result()
                    statuses.append(self._status(f"Yahoo FX {fin_ccy}/{quote_ccy}", fx_res,
                                                 url=QUOTE_URL.format(symbol=f"{fin_ccy}{quote_ccy}=X")))
                except Exception as e:
                    fx_err = e
                    statuses.append(self._status(f"Yahoo FX {fin_ccy}/{quote_ccy}", None, e))

        return build_company(symbol, info, info_res, stmts, stmt_res, hist, hist_res, fx_res, fx_err,
                             quote_ccy, div, fin_ccy, fin_div, statuses)

    def peer(self, symbol: str) -> PeerData:
        try:
            res = self._info(symbol)
        except Exception as e:
            return PeerData(symbol, "not found", ok=False, error=f"{type(e).__name__}: {e}")
        return build_peer(symbol, res.payload, res.fetched_at)


# ---------------------------------------------------------------------- normalisation
def _price_from(info: dict) -> float | None:
    return finite(info.get("currentPrice")) or finite(info.get("regularMarketPrice"))


def build_company(symbol, info, info_res, stmts, stmt_res, hist, hist_res, fx_res, fx_err,
                  quote_ccy, div, fin_ccy, fin_div, statuses) -> CompanyData:
    market = registry.market_for_symbol(symbol)
    q_at = info_res.fetched_at if info_res else None
    s_at = stmt_res.fetched_at if stmt_res else None
    h_at = hist_res.fetched_at if hist_res else None
    url = QUOTE_URL.format(symbol=symbol)
    surl = STATEMENT_URL.format(symbol=symbol)
    ccy = quote_ccy or market.currency
    minor_note = f"quoted in minor units ({info.get('currency')}), divided by {div}" if div != 1 else None

    def qfig(key, unit="", label=None, scale=1.0, note=None):
        v = finite(info.get(key))
        return fig(v * scale if v is not None else None, YAHOO, key, unit=unit, label=label or key,
                   as_of=q_at, fetched_at=q_at, url=url, note=note)

    price_raw = _price_from(info)
    price_key = "currentPrice" if finite(info.get("currentPrice")) else "regularMarketPrice"
    if price_raw is None and hist.get("close"):
        price_raw, price_key, q_at_price = hist["close"][-1], "history Close (latest)", h_at
    else:
        q_at_price = q_at
    price = fig(price_raw / div if price_raw is not None else None, YAHOO, price_key, unit=ccy,
                label="Price", as_of=q_at_price, fetched_at=q_at_price, url=url, note=minor_note)

    shares = qfig("sharesOutstanding", "shares", "Shares outstanding")
    if not shares.ok:
        shares = qfig("impliedSharesOutstanding", "shares", "Shares outstanding")

    # FX: reporting currency -> quote currency
    if fin_ccy and ccy and fin_ccy != ccy:
        if fx_res is not None:
            rate = finite(fx_res.payload)
            fx = fig(rate, YAHOO, f"{fin_ccy}{ccy}=X", unit="rate", label=f"FX {fin_ccy}/{ccy}",
                     as_of=fx_res.fetched_at, fetched_at=fx_res.fetched_at,
                     url=QUOTE_URL.format(symbol=f"{fin_ccy}{ccy}=X"))
        else:
            fx = na(f"FX {fin_ccy}/{ccy}", f"exchange rate unavailable ({fx_err})", unit="rate",
                    source=YAHOO)
    else:
        fx = fig(1.0, YAHOO, "same currency", unit="rate", label="FX", note="no conversion needed")
    fx_text = (f"{fin_ccy}→{ccy} {fx.value:.6g} at {fx.prov.fetched_at}" if fx.ok and fin_ccy != ccy
               else None)
    money_factor = (fx.value / fin_div) if fx.ok else None

    statements: dict[str, dict[str, Figure]] = {}
    for concept, (stmt, labels, is_money) in STATEMENT_ROWS.items():
        rows = stmts.get(stmt, {})
        series: dict[str, Figure] = {}
        for label in labels:
            if label in rows and rows[label]:
                for period in sorted(rows[label], reverse=True):
                    raw = rows[label][period]
                    if is_money:
                        if money_factor is None:
                            series[period] = na(concept, f"cannot convert {fin_ccy} to {ccy}: no FX rate",
                                                unit=ccy)
                            continue
                        val, unit = raw * money_factor, ccy
                    else:
                        val, unit = raw, "shares"
                    series[period] = fig(val, YAHOO, f"{stmt}: {label}", unit=unit, label=concept,
                                         period=period, as_of=period, fetched_at=s_at, url=surl,
                                         fx=fx_text if is_money else None)
                break
        statements[concept] = series

    derive_fcf(statements, ccy)

    ebitda_raw = finite(info.get("ebitda"))
    ebitda_ttm = fig(ebitda_raw * money_factor if ebitda_raw is not None and money_factor else None,
                     YAHOO, "ebitda (TTM)", unit=ccy, label="EBITDA (TTM)", as_of=q_at, fetched_at=q_at,
                     url=url, fx=fx_text)

    # Forward EPS in quote currency: price / forwardPE avoids Yahoo's ambiguous EPS currency.
    fpe = finite(info.get("forwardPE"))
    feps_raw = finite(info.get("forwardEps"))
    if price.ok and fpe and fpe > 0:
        forward_eps = calc(price.value / fpe, "Forward EPS (consensus)", "price ÷ Yahoo forwardPE",
                           [price, qfig("forwardPE", "x", "Forward P/E (Yahoo)")], unit=ccy)
    elif feps_raw is not None and fin_ccy == ccy:
        forward_eps = qfig("forwardEps", ccy, "Forward EPS (consensus)", scale=1.0 / div)
    else:
        forward_eps = na("Forward EPS (consensus)", "no consensus forward EPS from Yahoo", unit=ccy)

    closes = [c / div for c in hist.get("close", [])]
    dates = hist.get("dates", [])
    hsrc = dict(as_of=dates[-1] if dates else None, fetched_at=h_at, url=url)
    if closes:
        high = max(closes)
        high_52w = fig(high, YAHOO, "history Close max (1y)", unit=ccy, label="52-week high", **hsrc)

        def ret(n):
            if len(closes) > n and closes[-1 - n] > 0:
                return closes[-1] / closes[-1 - n] - 1
            return None
        return_6m = fig(ret(126), YAHOO, "history Close, 126 trading days", unit="pct",
                        label="6-month return", **hsrc)
        return_12m = fig(closes[-1] / closes[0] - 1 if closes[0] > 0 else None, YAHOO,
                         "history Close, 1 year", unit="pct", label="12-month return", **hsrc)
        rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
        vol = pstdev(rets) * math.sqrt(252) if len(rets) >= 20 else None
        volatility = fig(vol, YAHOO, "history Close, daily log returns × √252", unit="pct",
                         label="Annualised volatility (1y)", **hsrc)
    else:
        high_52w = qfig("fiftyTwoWeekHigh", ccy, "52-week high", scale=1.0 / div)
        return_6m = na("6-month return", "no price history", unit="pct", source=YAHOO)
        return_12m = na("12-month return", "no price history", unit="pct", source=YAHOO)
        volatility = na("Annualised volatility (1y)", "no price history", unit="pct", source=YAHOO)

    last_fy = None
    if finite(info.get("lastFiscalYearEnd")):
        last_fy = dt.datetime.fromtimestamp(info["lastFiscalYearEnd"], dt.timezone.utc).date().isoformat()

    return CompanyData(
        symbol=symbol, market_key=market.key,
        name=info.get("longName") or info.get("shortName") or symbol,
        currency=ccy, fin_currency=fin_ccy or ccy,
        price=price, shares=shares, fx=fx,
        beta=qfig("beta", "x", "Beta"),
        insider_pct=qfig("heldPercentInsiders", "pct", "Insider ownership"),
        forward_eps=forward_eps, high_52w=high_52w, return_6m=return_6m, return_12m=return_12m,
        volatility_1y=volatility, ebitda_ttm=ebitda_ttm, statements=statements,
        sector=info.get("sector") or "", industry=info.get("industry") or "",
        summary=info.get("longBusinessSummary") or "", quote_type=info.get("quoteType") or "EQUITY",
        last_fiscal_year_end=last_fy, sources=statuses,
        fetched_at=max([s.fetched_at for s in statuses if s.fetched_at] or [None], key=lambda x: x or ""),
    )


def build_peer(symbol: str, info: dict, fetched_at: str | None) -> PeerData:
    url = QUOTE_URL.format(symbol=symbol)
    if not info or _price_from(info) is None:
        return PeerData(symbol, "not found", ok=False, error="no quote from Yahoo")

    def q(key, label):
        return fig(info.get(key), YAHOO, key, unit="x", label=f"{symbol} {label}", as_of=fetched_at,
                   fetched_at=fetched_at, url=url)

    ps = q("priceToSalesTrailing12Months", "P/S")
    gm = fig(info.get("grossMargins"), YAHOO, "grossMargins", unit="pct", label=f"{symbol} gross margin",
             as_of=fetched_at, fetched_at=fetched_at, url=url)
    mcap = fig(info.get("marketCap"), YAHOO, "marketCap", label=f"{symbol} market cap",
               as_of=fetched_at, fetched_at=fetched_at, url=url)
    fcf = fig(info.get("freeCashflow"), YAHOO, "freeCashflow", label=f"{symbol} free cash flow (TTM)",
              as_of=fetched_at, fetched_at=fetched_at, url=url)
    same_ccy = (info.get("financialCurrency") or info.get("currency")) == info.get("currency")
    pgp = calc(ps.value / gm.value if ps.ok and gm.ok and gm.value > 0 else None, f"{symbol} P/GP",
               "P/S ÷ gross margin", [ps, gm], unit="x")
    pfcf = calc(mcap.value / fcf.value if mcap.ok and fcf.ok and fcf.value > 0 and same_ccy else None,
                f"{symbol} P/FCF", "market cap ÷ free cash flow (TTM)", [mcap, fcf], unit="x",
                reason_if_missing=None if same_ccy else "market cap and cash flow are in different currencies")
    return PeerData(
        symbol=symbol, name=info.get("shortName") or info.get("longName") or symbol, ok=True,
        multiples={"pe": q("trailingPE", "P/E"), "fwd_pe": q("forwardPE", "forward P/E"),
                   "pb": q("priceToBook", "P/B"), "ev_ebitda": q("enterpriseToEbitda", "EV/EBITDA"),
                   "ps": ps, "pgp": pgp, "pfcf": pfcf},
        gross_margin=gm,
    )


def info_keys_used() -> list[str]:  # documented for the contract tests
    return ["currentPrice", "regularMarketPrice", "currency", "financialCurrency", "sharesOutstanding",
            "beta", "heldPercentInsiders", "forwardPE", "forwardEps", "ebitda", "lastFiscalYearEnd",
            "longName", "sector", "industry", "quoteType"]

