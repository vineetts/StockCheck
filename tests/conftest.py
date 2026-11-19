import pytest

from app.config import load_config


@pytest.fixture
def cfg():
    return load_config()
