import pytest

from app.services import build_services


@pytest.fixture(scope="session")
def live(tmp_path_factory):
    """Real data sources with a throwaway database (fresh cache)."""
    return build_services(tmp_path_factory.mktemp("live") / "live.db")
