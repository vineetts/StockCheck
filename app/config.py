"""Configuration: `defaults.toml` merged with an optional user `config.toml`."""
from __future__ import annotations

import copy
import os
import tomllib
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULTS = Path(__file__).with_name("defaults.toml")


def merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = value
    return out


def load(path: Path | None = None) -> dict:
    with DEFAULTS.open("rb") as fh:
        cfg = tomllib.load(fh)
    user = path or Path(os.environ.get("STOCKCHECK_CONFIG", ROOT / "config.toml"))
    if user.exists():
        with user.open("rb") as fh:
            cfg = merge(cfg, tomllib.load(fh))
    return cfg


@lru_cache(maxsize=1)
def config() -> dict:
    return load()


def data_dir() -> Path:
    path = Path(os.environ.get("STOCKCHECK_DATA", ROOT / "data"))
    path.mkdir(parents=True, exist_ok=True)
    return path
