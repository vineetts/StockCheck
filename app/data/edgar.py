"""SEC EDGAR companyfacts, used to cross-check Yahoo for US filers (SPEC §5.1, §5.4)."""
from __future__ import annotations

import threading
import time
from datetime import date

import httpx

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
MIN_INTERVAL_S = 0.15               # SEC allows at most 10 requests a second

DURATION_TAGS = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"],
    "net_income_total": ["NetIncomeLoss"],
    "ocf": ["NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
}
LONG_DEBT = ["LongTermDebtNoncurrent"]
CURRENT_DEBT = ["DebtCurrent", "LongTermDebtCurrent"]
SHORT_DEBT = ["ShortTermBorrowings", "CommercialPaper"]


class EdgarClient:
    def __init__(self, user_agent: str, client: httpx.Client | None = None, attempts: int = 3,
                 backoff_s: float = 0.5):
        if not user_agent:
            raise ValueError("SEC_USER_AGENT is not set")
        self.http = client or httpx.Client(timeout=20)
        self.headers = {"User-Agent": user_agent}
        self.attempts, self.backoff_s = attempts, backoff_s
        self._lock, self._last = threading.Lock(), 0.0

    def _get(self, url: str) -> dict:
        for attempt in range(self.attempts):
            with self._lock:
                wait = MIN_INTERVAL_S - (time.monotonic() - self._last)
                if wait > 0:
                    time.sleep(wait)
                self._last = time.monotonic()
            try:
                r = self.http.get(url, headers=self.headers)
                if r.status_code != 429 and r.status_code < 500:
                    r.raise_for_status()
                    return r.json()
                error: Exception = httpx.HTTPStatusError(f"EDGAR answered {r.status_code}", request=r.request, response=r)
            except httpx.TransportError as exc:
                error = exc
            if attempt < self.attempts - 1:
                time.sleep(self.backoff_s * 2 ** attempt)
        raise error

    def ticker_map(self) -> dict[str, int]:
        return {v["ticker"].upper(): int(v["cik_str"]) for v in self._get(TICKERS_URL).values()}

    def facts(self, cik: int) -> dict:
        return extract(self._get(FACTS_URL.format(cik=cik)), cik)


def _filing_url(cik: int, accn: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/"


def _annual(tag: dict, unit: str, *, duration: bool) -> dict[str, dict]:
    """{period end: newest filed 10-K entry} for one XBRL tag."""
    out: dict[str, dict] = {}
    for e in tag.get("units", {}).get(unit, []):
        if e.get("form") not in ("10-K", "10-K/A"):
            continue
        if duration:
            if "start" not in e:
                continue
            days = (date.fromisoformat(e["end"]) - date.fromisoformat(e["start"])).days
            if not 350 <= days <= 380:
                continue
        if e["end"] not in out or e["filed"] > out[e["end"]]["filed"]:
            out[e["end"]] = e
    return out


def extract(raw: dict, cik: int) -> dict:
    """Only what reconciliation needs: {concept: {end: {value, field, url}}} plus the cover share count."""
    gaap = raw.get("facts", {}).get("us-gaap", {})
    out: dict[str, dict] = {}

    def pick(tags, duration):
        found: dict[str, dict] = {}
        for t in tags:
            for end, e in _annual(gaap.get(t, {}), "USD", duration=duration).items():
                found.setdefault(end, {"value": e["val"], "field": t, "url": _filing_url(cik, e["accn"])})
        return found

    for concept, tags in DURATION_TAGS.items():
        out[concept] = pick(tags, True)

    long, current, short = pick(LONG_DEBT, False), pick(CURRENT_DEBT, False), pick(SHORT_DEBT, False)
    out["debt"] = {}
    for end, item in long.items():
        parts = [item]
        if end in current:
            parts.append(current[end])
        if end in short and not (end in current and current[end]["field"] == "DebtCurrent"):
            parts.append(short[end])
        out["debt"][end] = {"value": sum(p["value"] for p in parts), "url": item["url"],
                            "field": " + ".join(p["field"] for p in parts)}

    covers = [e for e in raw.get("facts", {}).get("dei", {}).get("EntityCommonStockSharesOutstanding", {})
              .get("units", {}).get("shares", []) if e.get("form", "").startswith("10-")]
    if covers:
        e = max(covers, key=lambda e: (e["end"], e["filed"]))
        out["shares"] = {e["end"]: {"value": e["val"], "field": "EntityCommonStockSharesOutstanding",
                                    "url": _filing_url(cik, e["accn"])}}
    return out
