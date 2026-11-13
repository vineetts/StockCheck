"""Storage for imported trades and what-if positions (SPEC §19). Written only on explicit user
actions (Import, Add, Delete)."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from app.data.trades import Trade
from app.store.db import Database


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


class TradeStore:
    def __init__(self, db: Database):
        self.db = db

    def add_many(self, trades: list[Trade]) -> int:
        at = _now()
        with self.db._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                for t in trades:
                    self.db.execute(
                        "INSERT INTO trades (symbol, trade_date, side, units, price, brokerage, currency, fx_rate, "
                        "notes, source_file, imported_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (t.symbol, t.trade_date, t.side, t.units, t.price, t.brokerage, t.currency, t.fx_rate,
                         t.notes, t.source_file, at))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
        return len(trades)

    def list(self) -> list[Trade]:
        rows = self.db.query("SELECT * FROM trades ORDER BY trade_date, id")
        return [Trade(r["symbol"], r["trade_date"], r["side"], r["units"], r["price"], r["brokerage"],
                      r["currency"], r["fx_rate"], r["notes"] or "", r["id"], r["source_file"]) for r in rows]

    def delete(self, ids: list[int]) -> None:
        for i in ids:
            self.db.execute("DELETE FROM trades WHERE id = ?", (int(i),))

    def clear(self) -> None:
        self.db.execute("DELETE FROM trades")


@dataclass
class WhatIf:
    symbol: str
    buy_date: str
    amount: float | None = None  # base currency invested (alternative to units)
    units: float | None = None
    sell_date: str | None = None  # default: today
    projection_date: str | None = None  # future date for bear/base/bull scenarios
    bear: float | None = None  # annual return overrides
    base: float | None = None
    bull: float | None = None
    id: int | None = None


class WhatIfStore:
    def __init__(self, db: Database):
        self.db = db

    def add(self, w: WhatIf) -> int:
        cur = self.db.execute(
            "INSERT INTO whatifs (symbol, buy_date, amount, units, sell_date, projection_date, bear, base, bull, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (w.symbol, w.buy_date, w.amount, w.units, w.sell_date, w.projection_date, w.bear, w.base, w.bull, _now()))
        return cur.lastrowid

    def list(self) -> list[WhatIf]:
        return [WhatIf(r["symbol"], r["buy_date"], r["amount"], r["units"], r["sell_date"], r["projection_date"],
                       r["bear"], r["base"], r["bull"], r["id"])
                for r in self.db.query("SELECT * FROM whatifs ORDER BY id")]

    def delete(self, wid: int) -> None:
        self.db.execute("DELETE FROM whatifs WHERE id = ?", (int(wid),))
