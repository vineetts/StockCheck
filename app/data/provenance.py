"""Provenance for every figure (SPEC §5.5, §12).

A `Figure` is a value (or "not available" with a reason) plus where it came from. Calculated
figures carry their formula and the input figures, so the UI can expand any number into its
workings. Missing data is a Figure with value None and a reason, never a guess.
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Iterable

YAHOO = "Yahoo Finance (yfinance)"
EDGAR = "SEC EDGAR companyfacts"
CALC = "calculated"
USER = "user override"
CONFIG = "configured default"


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def finite(x: Any) -> float | None:
    """Float or None for missing, NaN or infinite values."""
    if x is None or isinstance(x, bool):
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


@dataclass(frozen=True)
class Provenance:
    source: str
    field: str
    period: str | None = None
    as_of: str | None = None
    fetched_at: str | None = None
    url: str | None = None
    fx: str | None = None
    formula: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class Figure:
    value: float | None
    prov: Provenance
    unit: str = ""  # currency code, "shares", "ratio", "pct", "x", "years", "pts"
    label: str = ""
    reason: str | None = None  # why not available
    estimate: str | None = None  # method, when the figure is an estimate (§12.3)
    inputs: tuple["Figure", ...] = field(default=(), compare=False)

    @property
    def ok(self) -> bool:
        return self.value is not None

    @property
    def v(self) -> float | None:
        return self.value

    def with_value(self, value: float | None, **changes) -> "Figure":
        return replace(self, value=value, **changes)

    def to_dict(self) -> dict:
        return asdict(self)


def fig(value: Any, source: str, fieldname: str, *, unit: str = "", label: str = "",
        period: str | None = None, as_of: str | None = None, fetched_at: str | None = None,
        url: str | None = None, fx: str | None = None, note: str | None = None,
        estimate: str | None = None) -> Figure:
    v = finite(value)
    return Figure(
        value=v,
        prov=Provenance(source=source, field=fieldname, period=period, as_of=as_of,
                        fetched_at=fetched_at, url=url, fx=fx, note=note),
        unit=unit, label=label or fieldname,
        reason=None if v is not None else f"{source} has no value for {fieldname}",
        estimate=estimate,
    )


def na(label: str, reason: str, *, unit: str = "", source: str = CALC) -> Figure:
    return Figure(value=None, prov=Provenance(source=source, field=label), unit=unit, label=label,
                  reason=reason)


def calc(value: Any, label: str, formula: str, inputs: Iterable[Figure] = (), *, unit: str = "",
         reason_if_missing: str | None = None, estimate: str | None = None,
         period: str | None = None, note: str | None = None) -> Figure:
    """A calculated figure. If value is missing, reason explains why."""
    ins = tuple(i for i in inputs if isinstance(i, Figure))
    v = finite(value)
    reason = None
    if v is None:
        missing = [i.label for i in ins if not i.ok]
        reason = reason_if_missing or (
            f"needs {', '.join(missing)}" if missing else "inputs do not allow this calculation")
    return Figure(value=v, prov=Provenance(source=CALC, field=label, period=period, formula=formula,
                                           note=note),
                  unit=unit, label=label, reason=reason, estimate=estimate, inputs=ins)


def user(value: Any, label: str, unit: str = "", note: str | None = None) -> Figure:
    return Figure(value=finite(value), prov=Provenance(source=USER, field=label, as_of=now_iso(),
                                                       note=note),
                  unit=unit, label=label)


def configured(value: Any, label: str, unit: str = "", note: str | None = None) -> Figure:
    return Figure(value=finite(value), prov=Provenance(source=CONFIG, field=label, note=note),
                  unit=unit, label=label)


def flatten(figures: Iterable[Figure]) -> list[Figure]:
    """All figures and their inputs, depth first, de-duplicated by identity."""
    out, seen = [], set()

    def walk(f: Figure):
        if id(f) in seen:
            return
        seen.add(id(f))
        out.append(f)
        for i in f.inputs:
            walk(i)

    for f in figures:
        walk(f)
    return out


Series = dict  # period (ISO date string, newest first) -> Figure


def values(series: Series) -> list[float]:
    """Non-missing values, newest first."""
    return [f.value for f in series.values() if f.ok]


def latest(series: Series) -> Figure | None:
    for f in series.values():
        if f.ok:
            return f
    return None
