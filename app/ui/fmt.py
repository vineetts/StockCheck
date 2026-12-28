"""Formatting and small display helpers."""
from __future__ import annotations

import re
from datetime import datetime

from app.core.metrics import years_between
from app.data.provenance import Figure

NA = "not available"
ICON = {"pass": ":material/check_circle:", "warn": ":material/warning:", "fail": ":material/cancel:",
        "na": ":material/remove:", "block": ":material/block:", "not run": ":material/remove:"}
COLOUR = {"pass": "green", "warn": "orange", "fail": "red", "block": "red"}


def pct(x, d=1):
    return NA if x is None else f"{x * 100:.{d}f}%"


def signed_pct(x, d=0):
    return NA if x is None else f"{x * 100:+.{d}f}%"


def pts(x):
    return NA if x is None else f"{x * 100:+.1f} pts"


def money(x, ccy=""):
    """A per-share amount. Below 1, two decimals would hide most of the number."""
    if x is None:
        return NA
    return f"{x:,.{4 if 0 < abs(x) < 1 else 2}f} {ccy}".strip()


def big(x, ccy=""):
    if x is None:
        return NA
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if abs(x) >= size:
            return f"{x / size:,.2f}{unit} {ccy}".strip()
    return f"{x:,.0f} {ccy}".strip()


def score(x):
    return NA if x is None else f"{x:.1f} / 5"


def md(text: str) -> str:
    """Escape text from outside so Streamlit shows it literally."""
    return re.sub(r"([\\`*_{}\[\]#$~|<>:])", r"\\\1", str(text))


def when(iso: str) -> str:
    """2026-12-24T18:00:01Z as 24 Dec 2026, 18:00 UTC."""
    try:
        t = datetime.fromisoformat(iso)
        return f"{t.day} {t:%b %Y, %H:%M} UTC"
    except ValueError:
        return iso


def status(s: str) -> str:
    colour = COLOUR.get(s)
    return f":{colour}[{ICON[s]}]" if colour else ICON[s]


def tree(fig: Figure, name: str, fmt=None, depth: int = 0, limit: int = 3) -> list[str]:
    """A figure's formula and inputs as an indented Markdown list."""
    shown = (fmt or auto)(fig.value) if fig.ok else NA
    lines = [f"{'    ' * depth}- **{md(name)}**: {md(shown)}. {md(fig.describe())}" + (f" [Source]({fig.url})" if fig.url else "")]
    if depth < limit:
        for n, f in fig.inputs:
            lines += tree(f, n, None, depth + 1, limit)
    return lines


def auto(x: float) -> str:
    if abs(x) >= 1e6:
        return big(x)
    return f"{x:,.4f}".rstrip("0").rstrip(".") if abs(x) < 100 else f"{x:,.2f}"


def growth_label(period: str) -> str:
    """period is "<older date> to <newer date>"."""
    older, _, newer = period.partition(" to ")
    years = years_between(newer, older) if newer else 1
    return "Latest year's growth" if years <= 1.5 else f"Yearly growth, last {years:.0f} years"
