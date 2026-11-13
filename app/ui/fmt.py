"""Formatting helpers for the UI. Missing values always read "not available"."""
from __future__ import annotations

import re

from app.data.provenance import Figure

NA = "not available"

_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~$:])")


def plain(text) -> str:
    """Escape Markdown so text from outside sources (Yahoo, uploaded files) shows as written: no links,
    images, HTML, LaTeX or Streamlit colour/icon directives. Use for every external string rendered
    through st.markdown, st.write, st.caption, st.subheader, st.warning and the like."""
    return _MD_SPECIAL.sub(r"\\\1", "" if text is None else str(text))


def pct(x, d=1, signed=False):
    if x is None:
        return NA
    return f"{x * 100:+.{d}f}%" if signed else f"{x * 100:.{d}f}%"


def money(x, ccy="", d=2):
    if x is None:
        return NA
    return f"{x:,.{d}f} {ccy}".strip()


def big(x, ccy=""):
    if x is None:
        return NA
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if abs(x) >= size:
            return f"{x / size:,.2f}{unit} {ccy}".strip()
    return f"{x:,.0f} {ccy}".strip()


def score(x):
    return NA if x is None else f"{x:.1f} / 5"


def figure(f: Figure | None, d: int = 2) -> str:
    """Format a Figure by its unit."""
    if f is None or not f.ok:
        return NA
    v, u = f.value, f.unit
    if u == "pct":
        return pct(v)
    if u == "pts":
        return f"{v * 100:+.1f} pts"
    if u in ("x", "ratio"):
        return f"{v:,.2f}x"
    if u == "score":
        return f"{v:.2f}"
    if u == "years":
        return f"{v:,.1f} years" if v != int(v) else f"{int(v)} years"
    if u == "shares":
        return big(v)
    if u == "rate":
        return f"{v:.6g}"
    if u and len(u) == 3 and abs(v) >= 1e6:
        return big(v, u)
    if u and len(u) == 3:
        return money(v, u, d)
    return f"{v:,.{d}f}"


def provenance(f: Figure | None) -> str:
    """One-paragraph provenance for hover text (§5.5)."""
    if f is None:
        return NA
    p = f.prov
    parts = [f"Source: {p.source}", f"Field: {p.field}"]
    if p.period:
        parts.append(f"Period: {p.period}")
    if p.as_of:
        parts.append(f"As of: {p.as_of}")
    if p.fetched_at:
        parts.append(f"Fetched: {p.fetched_at}")
    if p.fx:
        parts.append(f"FX: {p.fx}")
    if p.formula:
        parts.append(f"Formula: {p.formula}")
    if p.url:
        parts.append(f"URL: {p.url}")
    if f.estimate:
        parts.append(f"Estimate: {f.estimate}")
    if p.note:
        parts.append(f"Note: {p.note}")
    if not f.ok and f.reason:
        parts.append(f"Not available: {f.reason}")
    return "  \n".join(parts)


def workings(f: Figure, depth: int = 0, max_depth: int = 3) -> list[str]:
    """Markdown lines: the figure, its formula, and its inputs (calculated values show inputs, §12.1)."""
    pad = "  " * depth
    line = f"{pad}- **{f.label}**: {figure(f)}"
    if f.prov.formula:
        line += f" = {f.prov.formula}"
    else:
        line += f" ({f.prov.source}: {f.prov.field}{', ' + f.prov.period if f.prov.period else ''})"
    if f.estimate:
        line += f" _[estimate: {f.estimate}]_"
    if not f.ok and f.reason:
        line += f" _(not available: {f.reason})_"
    out = [line]
    if depth < max_depth:
        for i in f.inputs:
            out += workings(i, depth + 1, max_depth)
    return out
