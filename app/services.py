"""Wiring: database, cache, data sources and job runner. The UI holds one instance."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.config import db_path, load_config, load_env, sec_user_agent
from app.core.overrides import Overrides
from app.data.cache import Cache
from app.data.edgar import EdgarSource
from app.data.history import HistorySource
from app.data.resolve import Resolution, resolve
from app.data.yahoo import YahooSource
from app.jobs import JobRunner
from app.pipeline import Fetched, fetch
from app.store.db import Database
from app.store.trades import TradeStore, WhatIfStore


@dataclass
class Services:
    cfg: dict
    db: Database
    cache: Cache
    source: YahooSource
    edgar: EdgarSource
    jobs: JobRunner
    history: HistorySource | None = field(default=None)
    trades: TradeStore | None = field(default=None)
    whatifs: WhatIfStore | None = field(default=None)

    def __post_init__(self):
        if self.history is None:
            self.history = HistorySource(self.cache, self.cfg, ticker_factory=getattr(self.source, "ticker", None),
                                         offline=getattr(self.source, "offline", False))
        self.trades = self.trades or TradeStore(self.db)
        self.whatifs = self.whatifs or WhatIfStore(self.db)


def build_services(path=None, offline: bool = False, cfg: dict | None = None, **source_kwargs) -> Services:
    load_env()
    cfg = cfg or load_config()
    db = Database(path or db_path())
    cache = Cache(db)
    source = YahooSource(cache, cfg, offline=offline, **source_kwargs)
    edgar = EdgarSource(cache, cfg, sec_user_agent(), offline=offline)
    return Services(cfg, db, cache, source, edgar, JobRunner(db, cfg["jobs"]["max_workers"]))


@dataclass
class FetchJobResult:
    resolution: Resolution
    fetched: Fetched | None


def fetch_job(svc: Services, raw: str, market_key: str | None, peer_inputs: list[str]):
    """Background job body: resolve the ticker (may need a name search), then fetch everything."""
    def run(progress):
        progress(0.01, f"Resolving '{raw}'")
        res = resolve(raw, market_key, svc.source.search)
        if not res.symbol:
            return FetchJobResult(res, None)
        peers = []
        for p in peer_inputs:
            pr = resolve(p, market_key, svc.source.search)
            if pr.symbol and pr.symbol != res.symbol and pr.symbol not in peers:
                peers.append(pr.symbol)
        return FetchJobResult(res, fetch(res.symbol, peers, svc.source, svc.edgar, svc.cfg, progress))
    return run


def summarise_fetch(r: FetchJobResult) -> dict:
    if r.fetched is None:
        return {"resolved": None, "message": r.resolution.message}
    co = r.fetched.company
    return {"resolved": co.symbol, "how": r.resolution.how, "name": co.name,
            "peers": [p.symbol for p in r.fetched.peers], "fetch_seconds": r.fetched.seconds}


def history_job(svc: Services, symbols: list[str], start: str):
    """Background job body: profiles, daily price/dividend/split history and FX for every symbol."""
    def run(progress):
        return svc.history.fetch_all(sorted(set(symbols)), start, svc.cfg["performance"]["base_currency"], progress)
    return run


__all__ = ["Services", "build_services", "fetch_job", "summarise_fetch", "history_job", "Overrides"]
