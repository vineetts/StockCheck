"""SEC EDGAR companyfacts adapter (US fundamentals cross-check, SPEC §5.1, §5.4).

Requires SEC_USER_AGENT in .env (a declared User-Agent with contact email). Requests are
rate-limited below SEC fair-access limits and retried with backoff on transient errors.
"""
from __future__ import annotations

import datetime as dt
import threading
import time
from typing import Callable

import httpx

from app.data.cache import Cache

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
FILING_INDEX_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik:010d}&type=10-K"

# concept -> list of (taxonomy, tag, unit). First tag with a value for the period wins.
CONCEPTS: dict[str, list[tuple[str, str, str]]] = {
    "revenue": [("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax", "USD"),
                ("us-gaap", "Revenues", "USD"),
                ("us-gaap", "SalesRevenueNet", "USD"),
                ("us-gaap", "RevenueFromContractWithCustomerIncludingAssessedTax", "USD")],
    "net_income": [("us-gaap", "NetIncomeLossAvailableToCommonStockholdersBasic", "USD"),
                   ("us-gaap", "NetIncomeLoss", "USD")],
    "ocf": [("us-gaap", "NetCashProvidedByUsedInOperatingActivities", "USD"),
            ("us-gaap", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations", "USD")],
    "shares": [("us-gaap", "CommonStockSharesOutstanding", "shares"),
               ("dei", "EntityCommonStockSharesOutstanding", "shares")],
}
# Debt excluding leases = long-term debt (incl. current portion) + short-term borrowings + CP.
DEBT_CURRENT = ("us-gaap", "LongTermDebtCurrent", "USD")
DURATION_CONCEPTS = {"revenue", "net_income", "ocf"}
ANNUAL_FORMS = {"10-K", "10-K/A", "10-KT"}


class RateLimiter:
    def __init__(self, per_second: float):
        self.interval = 1.0 / per_second
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self):
        with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self.interval
        if delay > 0:
            time.sleep(delay)


class EdgarSource:
    def __init__(self, cache: Cache, cfg: dict, user_agent: str | None,
                 client: httpx.Client | None = None, offline: bool = False,
                 sleep: Callable[[float], None] = time.sleep):
        self.cache = cache
        self.cfg = cfg
        self.user_agent = user_agent
        self.offline = offline
        self.sleep = sleep
        self.limiter = RateLimiter(cfg["data"]["sec_max_requests_per_s"])
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(self.user_agent)

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=self.cfg["data"]["http_timeout_s"],
                                        headers={"User-Agent": self.user_agent or "",
                                                 "Accept-Encoding": "gzip, deflate"})
        return self._client

    def _get_json(self, url: str):
        retries = self.cfg["data"]["http_retries"]
        last: Exception | None = None
        for attempt in range(retries + 1):
            self.limiter.wait()
            try:
                r = self._http().get(url, headers={"User-Agent": self.user_agent or ""})
                if r.status_code in (429, 500, 502, 503, 504):
                    raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                r.raise_for_status()
                return r.json()
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                last = e
                status = getattr(getattr(e, "response", None), "status_code", None)
                if status is not None and status not in (429, 500, 502, 503, 504):
                    raise
                if attempt < retries:
                    self.sleep(2 ** attempt)
        raise last  # type: ignore[misc]

    def cik_for(self, symbol: str) -> int | None:
        if not self.configured:
            raise RuntimeError("SEC_USER_AGENT is not set in .env")
        res = self.cache.get_or_fetch("edgar:tickers", self.cfg["data"]["cache_ttl_s"]["edgar_tickers"],
                                      lambda: self._get_json(TICKERS_URL), offline=self.offline)
        want = symbol.upper().replace(".", "-")
        for row in res.payload.values():
            if str(row.get("ticker", "")).upper().replace(".", "-") == want:
                return int(row["cik_str"])
        return None

    def company_facts(self, cik: int) -> tuple[dict, str, str]:
        """(facts json, fetched_at, url)."""
        url = FACTS_URL.format(cik=cik)
        res = self.cache.get_or_fetch(f"edgar:facts:{cik}", self.cfg["data"]["cache_ttl_s"]["edgar_facts"],
                                      lambda: self._get_json(url), offline=self.offline)
        return res.payload, res.fetched_at, url


# ---------------------------------------------------------------------- fact extraction
def _days(a: str, b: str) -> int:
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def annual_facts(facts: dict, taxonomy: str, tag: str, unit: str, duration: bool) -> dict[str, dict]:
    """{period_end: {value, filed, form, accn}} from annual (10-K) filings, latest filing wins."""
    try:
        entries = facts["facts"][taxonomy][tag]["units"][unit]
    except (KeyError, TypeError):
        return {}
    out: dict[str, dict] = {}
    for e in entries:
        if e.get("form") not in ANNUAL_FORMS or "end" not in e or e.get("val") is None:
            continue
        if duration:
            if not e.get("start") or not (350 <= _days(e["start"], e["end"]) <= 380):
                continue
        prev = out.get(e["end"])
        if prev is None or str(e.get("filed", "")) > prev["filed"]:
            out[e["end"]] = {"value": float(e["val"]), "filed": str(e.get("filed", "")),
                             "form": e.get("form"), "accn": e.get("accn"), "tag": f"{taxonomy}:{tag}"}
    return out


def concept_values(facts: dict, concept: str) -> dict[str, dict]:
    """Merged annual values for a concept across candidate tags (first tag per period wins)."""
    out: dict[str, dict] = {}
    for taxonomy, tag, unit in CONCEPTS[concept]:
        for end, v in annual_facts(facts, taxonomy, tag, unit, concept in DURATION_CONCEPTS).items():
            out.setdefault(end, v)
    return out


def debt_values(facts: dict) -> dict[str, dict]:
    """Total debt excluding lease liabilities, per balance-sheet date."""
    ltd = annual_facts(facts, "us-gaap", "LongTermDebt", "USD", False)
    ltd_nc = annual_facts(facts, "us-gaap", "LongTermDebtNoncurrent", "USD", False)
    ltd_c = annual_facts(facts, "us-gaap", *DEBT_CURRENT[1:], False)
    stb = annual_facts(facts, "us-gaap", "ShortTermBorrowings", "USD", False)
    cp = annual_facts(facts, "us-gaap", "CommercialPaper", "USD", False)
    ends = set(ltd) | set(ltd_nc)
    out = {}
    for end in ends:
        if end in ltd:
            base, tags = ltd[end]["value"], ["us-gaap:LongTermDebt"]
        else:
            base = ltd_nc[end]["value"] + (ltd_c[end]["value"] if end in ltd_c else 0.0)
            tags = ["us-gaap:LongTermDebtNoncurrent"] + (["us-gaap:LongTermDebtCurrent"] if end in ltd_c else [])
        extra = 0.0
        for part, name in ((stb, "ShortTermBorrowings"), (cp, "CommercialPaper")):
            if end in part:
                extra += part[end]["value"]
                tags.append(f"us-gaap:{name}")
        src = ltd.get(end) or ltd_nc.get(end)
        out[end] = {"value": base + extra, "filed": src["filed"], "form": src["form"], "accn": src["accn"],
                    "tag": " + ".join(tags)}
    return out
