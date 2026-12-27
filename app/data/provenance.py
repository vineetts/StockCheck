"""Figures that carry where they came from (SPEC §5.5, §12).

A `Figure` is either a sourced value, a calculated value (formula + input
figures) or a missing value with a reason. It is never a bare number.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace


def number(x) -> float | None:
    """A finite float, or None. Never raises."""
    if isinstance(x, bool):
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


@dataclass(frozen=True)
class Figure:
    value: float | None
    source: str = ""
    field: str = ""
    period: str = ""
    as_of: str = ""
    fetched_at: str = ""
    url: str = ""
    fx: str = ""                # e.g. "USD to AUD at 1.5312 (2026-12-24T21:00:00Z)"
    formula: str = ""
    inputs: tuple = ()          # ((name, Figure), ...)
    estimate: str = ""          # how it was estimated, when it is an estimate
    reason: str = ""            # why it is missing

    @property
    def ok(self) -> bool:
        return self.value is not None

    def with_(self, **changes) -> "Figure":
        return replace(self, **changes)

    def to_dict(self) -> dict:
        d = {k: v for k, v in asdict(replace(self, inputs=())).items() if v not in ("", ())}
        d["value"] = self.value
        if self.inputs:
            d["inputs"] = [[n, f.to_dict()] for n, f in self.inputs]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Figure":
        d = dict(d)
        d["inputs"] = tuple((n, cls.from_dict(f)) for n, f in d.get("inputs", []))
        return cls(**d)

    def describe(self) -> str:
        """One-line provenance for display."""
        if not self.ok:
            return f"Not available: {self.reason or 'no data'}"
        if self.formula:
            text = f"Calculated: {self.formula}"
        else:
            text = ", ".join(x for x in (self.source, self.field) if x)
        if self.period:
            text += f", period {self.period}"
        if self.as_of:
            text += f", as of {self.as_of}"
        if self.fx:
            text += f", {self.fx}"
        if self.fetched_at:
            text += f", fetched {self.fetched_at}"
        if self.estimate:
            text += f". Estimate: {self.estimate}"
        return text


def missing(reason: str) -> Figure:
    return Figure(None, reason=reason)


def calc(value, formula: str, inputs: dict[str, Figure] | None = None, *, reason: str = "",
         period: str = "", estimate: str = "") -> Figure:
    """A calculated figure. If the value is missing, the reason names missing inputs."""
    items = tuple((inputs or {}).items())
    value = number(value)
    if value is None and not reason:
        gone = [n for n, f in items if not f.ok]
        reason = f"needs {', '.join(gone)}" if gone else "cannot be calculated from the reported figures"
    if value is not None and not estimate:
        estimated = [n for n, f in items if f.estimate]
        if estimated:
            estimate = f"uses estimated {', '.join(estimated)}"
    return Figure(value, formula=formula, inputs=items, period=period,
                  estimate=estimate if value is not None else "",
                  reason=reason if value is None else "")
