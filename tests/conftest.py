import copy

import pytest

from app.config import load
from app.core.analysis import analyse
from app.data.cache import Cache
from app.data.service import DataService
from app.store.db import Database
from tests.fixtures.companies import NOW, FakeProvider


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Tests never read the developer's settings, database or secrets."""
    monkeypatch.setenv("STOCKCHECK_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("STOCKCHECK_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)


@pytest.fixture
def cfg():
    return copy.deepcopy(load())


class Clock:
    def __init__(self):
        self.now = NOW.timestamp()

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def provider():
    return FakeProvider()


@pytest.fixture
def cache(tmp_path, clock):
    return Cache(Database(tmp_path / "t.db"), clock)


@pytest.fixture
def service(cache, provider, cfg):
    return DataService(cache, provider, None, cfg)


@pytest.fixture
def company(service):
    return service.company


@pytest.fixture
def run(service, cfg):
    def go(symbol, peers=(), ov=None, cfg=cfg):
        return analyse(service.company(symbol), service.peers(list(peers)), ov, cfg, NOW.date())
    return go
