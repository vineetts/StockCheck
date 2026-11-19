"""Trade-history import (SPEC §19.1): the generic CSV template, or any broker's CSV through a
column mapping. Rows that cannot be read are reported with their line number and reason;
nothing is guessed silently."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field

import pandas as pd

from app.data import registry
from app.data.resolve import to_symbol

FIELDS = {
    "date": "Trade date",
    "ticker": "Ticker / code",
    "market": "Market or exchange (optional)",
    "side": "Buy or sell (optional if units are signed)",
    "units": "Units / quantity",
    "price": "Price per unit (optional if value is given)",
    "value": "Trade value / consideration (optional)",
    "brokerage": "Brokerage / fees (optional)",
    "currency": "Currency (optional; defaults to the market's)",
    "fx_rate": "FX rate to AUD (optional; default: that day's rate)",
    "notes": "Notes (optional)",
}
REQUIRED = ("date", "ticker", "units")

# Normalised header (lower case, letters and digits only) -> field. Covers the common broker exports.
SYNONYMS = {
    "date": ["date", "tradedate", "transactiondate", "confirmationdate", "dealdate", "datetime", "tradetime",
             "executiondate", "orderdate", "settlementdate", "settledate"],
    "ticker": ["ticker", "code", "symbol", "securitycode", "asxcode", "stock", "stockcode", "instrumentcode",
               "instrument", "security", "epic", "tickersymbol", "investment"],
    "market": ["market", "exchange", "marketcode", "listing", "exchangecode", "venue"],
    "side": ["type", "side", "action", "buysell", "transactiontype", "tradetype", "ordertype", "direction",
             "details", "buyorsell"],
    "units": ["units", "quantity", "qty", "shares", "volume", "numberofshares", "unitsquantity", "filledqty",
              "noofunits"],
    "price": ["price", "tradeprice", "unitprice", "averageprice", "avgprice", "priceperunit", "pricepershare",
              "executionprice", "fillprice", "tprice"],
    "value": ["value", "consideration", "tradevalue", "amount", "grossamount", "proceeds", "total", "netamount",
              "netvalue", "cost"],
    "brokerage": ["brokerage", "commission", "fees", "fee", "brokeragefees", "commfee", "ibcommission",
                  "charges", "transactionfee"],
    "currency": ["currency", "ccy", "tradecurrency", "currencycode", "instrumentcurrency"],
    "fx_rate": ["fxrate", "exchangerate", "fxtoaud", "fxratetoaud", "fx", "rate"],
    "notes": ["notes", "comment", "comments", "reference", "description", "memo"],
}
MARKET_ALIASES = {
    "ASX": "AU", "AU": "AU", "AX": "AU", "AUS": "AU", "CHIX": "AU", "CXA": "AU",
    "NASDAQ": "US", "NYSE": "US", "US": "US", "USA": "US", "AMEX": "US", "ARCA": "US", "NYSEARCA": "US",
    "BATS": "US", "NMS": "US", "NYQ": "US",
    "LSE": "UK", "LON": "UK", "UK": "UK", "L": "UK", "XETRA": "DE", "IBIS": "DE", "TSE": "JP", "TYO": "JP",
    "NSE": "IN-NSE", "BSE": "IN-BSE", "EPA": "FR", "SBF": "FR", "AEB": "NL", "SWX": "CH", "EBS": "CH",
    "BIT": "IT", "BME": "ES", "SFB": "SE", "CPH": "DK", "OSE": "NO", "HEL": "FI", "EBR": "BE",
}
BUY_WORDS = {"buy", "b", "bought", "purchase", "bot", "buytoopen", "applied", "application"}
SELL_WORDS = {"sell", "s", "sold", "sale", "sld", "selltoclose"}

TEMPLATE_CSV = (
    "date,ticker,market,side,units,price,brokerage,currency,fx_rate,notes\n"
    "2021-08-16,BHP,AU,buy,100,48.50,9.50,AUD,,first parcel\n"
    "2022-03-02,AAPL,US,buy,20,166.56,0,USD,1.3790,\n"
    "2023-11-20,BHP,AU,sell,40,45.10,9.50,AUD,,\n"
)


def norm_header(h: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(h).lower())


@dataclass
class Trade:
    symbol: str  # Yahoo symbol
    trade_date: str  # ISO date
    side: str  # BUY | SELL
    units: float
    price: float  # per unit, trade currency (major units)
    brokerage: float
    currency: str
    fx_rate: float | None = None  # trade currency -> base currency, when the broker gave one
    notes: str = ""
    id: int | None = None
    source_file: str | None = None

    def key(self) -> tuple:
        return (self.symbol, self.trade_date, self.side, round(self.units, 6), round(self.price, 6))


@dataclass
class RowError:
    line: int  # line in the file (header = 1)
    message: str


@dataclass
class ParseResult:
    trades: list[Trade] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    rows_read: int = 0


def read_csv(data: bytes | str) -> pd.DataFrame:
    text = data.decode("utf-8-sig", errors="replace") if isinstance(data, bytes) else data
    # some broker exports put title lines above the header: start at the first line with ≥ 3 non-empty cells
    lines = text.splitlines()
    sep = max([",", ";", "\t"], key=lambda s: sum(ln.count(s) for ln in lines[:20]))

    def cells(ln):
        return sum(1 for c in next(csv.reader([ln], delimiter=sep), []) if c.strip())
    start = next((i for i, ln in enumerate(lines) if cells(ln) >= 3), 0)
    body = "\n".join(lines[start:])
    df = pd.read_csv(io.StringIO(body), sep=sep, dtype=str, keep_default_na=False, skip_blank_lines=True)
    df.attrs["header_line"] = start + 1
    return df


def detect_mapping(columns: list[str]) -> dict[str, str | None]:
    """Field -> column, from header synonyms. The user can change any of these in the UI."""
    norm = {c: norm_header(c) for c in columns}
    out: dict[str, str | None] = {}
    used: set[str] = set()
    for fld, words in SYNONYMS.items():
        hit = None
        for w in words:  # synonym order is priority order
            hit = next((c for c, n in norm.items() if n == w and c not in used), None)
            if hit:
                break
        out[fld] = hit
        if hit:
            used.add(hit)
    return out


def _num(s: str) -> float | None:
    if s is None:
        return None
    t = str(s).strip()
    if not t:
        return None
    neg = t.startswith("(") and t.endswith(")")
    t = re.sub(r"[^0-9.\-eE]", "", t)
    if t in ("", "-", "."):
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return -abs(v) if neg else v


def _market_key(raw: str | None, default: str) -> str | None:
    if raw is None or not str(raw).strip():
        return default
    r = str(raw).strip().upper()
    if r in registry.MARKETS:
        return r
    r = r.lstrip(".")
    return MARKET_ALIASES.get(r)


def parse_trades(df: pd.DataFrame, mapping: dict[str, str | None], default_market: str = "AU",
                 dayfirst: bool = True, source_file: str | None = None, max_rows: int = 20000) -> ParseResult:
    res = ParseResult()
    missing = [f for f in REQUIRED if not mapping.get(f)]
    if not mapping.get("price") and not mapping.get("value"):
        missing.append("price or value")
    if missing:
        res.errors.append(RowError(1, "map these columns first: " + ", ".join(missing)))
        return res
    if len(df) > max_rows:
        res.errors.append(RowError(1, f"file has {len(df)} rows; the limit is {max_rows}"))
        return res
    header_line = df.attrs.get("header_line", 1)

    def col(row, fld):
        c = mapping.get(fld)
        return row[c] if c and c in row else None

    for i, row in df.iterrows():
        line = header_line + 1 + int(i)
        res.rows_read += 1
        if all(not str(v).strip() for v in row.values):
            continue
        errs = []
        raw_date = str(col(row, "date") or "").strip()
        d = None
        if raw_date:
            iso = re.match(r"^\d{4}-\d{2}-\d{2}", raw_date)
            try:
                d = pd.to_datetime(raw_date[:10] if iso else raw_date, dayfirst=not iso and dayfirst)
            except (ValueError, OverflowError):
                d = None
        if d is None or pd.isna(d):
            errs.append(f"date '{raw_date}' not recognised")
        ticker = str(col(row, "ticker") or "").strip()
        if not ticker:
            errs.append("no ticker")
        mk = _market_key(col(row, "market"), default_market)
        if mk is None:
            errs.append(f"market '{col(row, 'market')}' not recognised (use AU, US, UK, ... or an exchange name)")
        units = _num(col(row, "units"))
        if units is None or units == 0:
            errs.append(f"units '{col(row, 'units')}' not a non-zero number")
        side_raw = norm_header(col(row, "side") or "")
        if side_raw in BUY_WORDS or (side_raw and any(side_raw.startswith(w) for w in ("buy", "bought", "purchase"))):
            side = "BUY"
        elif side_raw in SELL_WORDS or (side_raw and any(side_raw.startswith(w) for w in ("sell", "sold", "sale"))):
            side = "SELL"
        elif not side_raw and units is not None and units != 0:
            side = "SELL" if units < 0 else "BUY"
        else:
            side = None
            if side_raw:
                errs.append(f"type '{col(row, 'side')}' is not a buy or sell (dividends, splits and transfers "
                            "are not imported: dividends come from price history)")
            else:
                errs.append("no buy/sell type")
        price = _num(col(row, "price"))
        value = _num(col(row, "value"))
        note = str(col(row, "notes") or "").strip()
        if (price is None or price == 0) and value is not None and units:
            price = abs(value) / abs(units)
            note = (note + "; " if note else "") + "price = value ÷ units"
        if price is None or price < 0:
            errs.append(f"price '{col(row, 'price')}' not a number")
        brokerage = _num(col(row, "brokerage")) or 0.0
        fx = _num(col(row, "fx_rate"))
        if fx is not None and fx <= 0:
            errs.append("fx_rate must be positive")
        if errs:
            if side is None and side_raw:  # a non-trade row (dividend, transfer, split): skip and report
                res.warnings.append(f"line {line}: skipped non-trade row ({col(row, 'side')})")
                continue
            res.errors.append(RowError(line, "; ".join(errs)))
            continue
        market = registry.MARKETS[mk]
        ccy = (str(col(row, "currency") or "").strip().upper() or market.currency)
        res.trades.append(Trade(
            symbol=to_symbol(ticker, mk), trade_date=d.date().isoformat(), side=side, units=abs(units),
            price=price, brokerage=abs(brokerage), currency=ccy, fx_rate=fx, notes=note, source_file=source_file))
    # warnings, not errors: a share split (applied later from price history) can make a valid sell look too big
    res.warnings += [e.message for e in check_sequence(res.trades)]
    return res


def check_sequence(trades: list[Trade], existing: list[Trade] | None = None) -> list[RowError]:
    """A sell may not exceed the units held at that date (splits are applied later, from price
    history, so a sell after a split is checked against split-adjusted units by the engine)."""
    errs = []
    held: dict[str, float] = {}
    for t in sorted((existing or []) + trades, key=lambda t: (t.trade_date, t.side != "BUY")):
        h = held.get(t.symbol, 0.0)
        if t.side == "BUY":
            held[t.symbol] = h + t.units
        else:
            if t.units > h + 1e-9:
                errs.append(RowError(0, f"{t.symbol} {t.trade_date}: sells {t.units:g} units but only {h:g} "
                                        "held before splits (check for a missing buy or a share split)"))
            held[t.symbol] = h - t.units
    return errs


def dedupe(new: list[Trade], existing: list[Trade]) -> tuple[list[Trade], int]:
    keys = {t.key() for t in existing}
    out, dup = [], 0
    for t in new:
        if t.key() in keys:
            dup += 1
        else:
            out.append(t)
            keys.add(t.key())
    return out, dup
