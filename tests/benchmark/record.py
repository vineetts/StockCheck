"""Fetch the benchmark companies live and record the phase inputs, so the offline suite can check them.

Run with: python -m tests.benchmark.record
"""
from __future__ import annotations

import json
import tempfile
import time
from datetime import date
from pathlib import Path

from app.config import config
from app.core import metrics
from app.data.cache import Cache
from app.data.service import DataService
from app.store.db import Database
from tests.benchmark.companies import COMPANIES

RECORDING = Path(__file__).with_name("recorded.json")
INPUTS = {"growth": "growth", "op_margin": "op_margin", "capital_return": "capital_return_ratio", "margin_trend": "op_margin_trend"}


def main():
    cfg, rows, errors = config(), {}, {}
    with tempfile.TemporaryDirectory() as tmp:
        service = DataService(Cache(Database(Path(tmp) / "b.db")))
        for symbol in COMPANIES:
            start = time.time()
            try:
                m = metrics.compute(service.company(symbol), cfg)
                if not m.period:
                    raise ValueError("no financial statements, possibly delisted")
                rows[symbol] = {"period": m.period, "years": int(m.v("history_years") or 0),
                                **{k: None if m.v(v) is None else round(m.v(v), 5) for k, v in INPUTS.items()}}
                print(f"{symbol}: {rows[symbol]} in {time.time() - start:.1f} s")
            except Exception as exc:
                errors[symbol] = f"{type(exc).__name__}: {exc}"
                print(f"{symbol}: {errors[symbol]}")
    if len(rows) < 40:
        raise SystemExit(f"Only {len(rows)} companies fetched, so nothing was recorded.")
    RECORDING.write_text(json.dumps({"recorded": date.today().isoformat(), "source": "Yahoo Finance",
                                     "companies": rows, "errors": errors}, indent=1) + "\n")


if __name__ == "__main__":
    main()
