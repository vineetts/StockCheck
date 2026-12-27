"""Gate 2, code checks only: agent output is checked before any AI review (SPEC §11.3).

No agents exist yet (Phase 3). An agent output is a dict with `claims`, each
`{text, citations: [{source_id, passage, page?}]}`, plus agent-specific fields
described by a JSON schema.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

import jsonschema

from app.qa.citations import Source, normalise, verify


@dataclass(frozen=True)
class Fact:
    """A data-layer value. `kind` is "money", "percent" (as a fraction), "multiple" or "count"."""
    name: str
    value: float
    kind: str = "money"


@dataclass(frozen=True)
class Issue:
    check: str
    severity: str                   # fail or warn
    where: str
    detail: str


@dataclass
class GateResult:
    issues: list[Issue] = field(default_factory=list)
    checks_run: int = 0

    @property
    def passed(self) -> bool:
        return not any(i.severity == "fail" for i in self.issues)

    def failed_claims(self) -> set[int]:
        return {int(m[1]) for i in self.issues if i.severity == "fail" and (m := re.match(r"claims\[(\d+)\]", i.where))}


_SCALE = {"thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "mn": 1e6, "billion": 1e9, "bn": 1e9, "b": 1e9,
          "trillion": 1e12, "tn": 1e12, "t": 1e12}
_NUMBER = re.compile(
    r"(?<![\w.,])(?P<sign>[-+(]?)\s?(?:[A-Z]{0,3}[$€£¥₹]\s?)?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<pct>%|per ?cent\b|percentage points?\b|pts?\b)|\s?(?P<scale>thousand|million|billion|trillion|bn|mn|tn|[kmbt])\b"
    r"|(?P<mult>x|×)(?!\w))?", re.IGNORECASE)
_NOT_FIGURES = re.compile(
    r"\b(?:FY|CY|H[12]|Q[1-4]|page|section|note|item|phase|form|rule of)\s?-?\d+(?:-K|-Q)?\b|\b10-[KQ]\b"
    r"|\b\d{4}-\d{2}-\d{2}\b"
    r"|\b\d{1,2}\s(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*(?:\s\d{4})?\b"
    r"|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s\d{1,2}(?:,?\s\d{4})?\b", re.IGNORECASE)


def numbers_in(text: str) -> list[tuple[str, float, bool]]:
    """(as written, value, is a percentage) for every figure. Dates, years and labels such as FY25 are skipped."""
    out = []
    text = normalise(text)
    for m in _NUMBER.finditer(_NOT_FIGURES.sub(lambda x: " " * len(x.group()), text)):
        raw = m["num"].replace(",", "")
        value = float(raw)
        plain = not (m["pct"] or m["scale"] or m["mult"])
        if plain and "," not in m["num"] and re.fullmatch(r"(?:19|20)\d{2}", raw) and not re.search(r"[$€£¥₹]", m.group()):
            continue
        if m["scale"]:
            value *= _SCALE[m["scale"].lower()]
        out.append((m.group().strip(" ("), value, bool(m["pct"])))
    return out


def _matches(value: float, percent: bool, facts: list[Fact], cfg: dict) -> bool:
    """Sizes are compared without sign, because text says "fell 5%" for -5%."""
    g = cfg["agent_gate"]
    for f in facts:
        if percent != (f.kind == "percent"):
            continue
        actual = abs(f.value)
        if percent:
            if abs(value - actual * 100) <= g["percent_tolerance_pts"] + 1e-9:
                return True
        elif abs(value - actual) <= g["number_tolerance"] * actual + 1e-9:
            return True
    return False


def check(output: dict, schema: dict, sources: dict[str, Source], facts: list[Fact], cfg: dict,
          news_window: tuple[date, date] | None = None) -> GateResult:
    r = GateResult()

    def issue(name, where, detail, severity="fail"):
        r.issues.append(Issue(name, severity, where, detail))

    r.checks_run += 1
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(output), key=lambda e: list(map(str, e.path)))
    for e in errors:
        issue("schema", "/".join(map(str, e.path)) or "output", e.message)
    if errors:
        return r                    # the remaining checks assume the right shape

    for name, value in (output.get("scores") or {}).items():
        r.checks_run += 1
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 5):
            issue("score range", f"scores/{name}", f"{value} is outside 0 to 5")
    limit = cfg["agent_gate"]["max_weight_adjustment"]
    for i, adj in enumerate(output.get("weight_adjustments") or []):
        r.checks_run += 1
        points = adj.get("points")
        if isinstance(points, bool) or not isinstance(points, (int, float)) or not abs(points) <= limit:
            issue("weight adjustment", f"weight_adjustments[{i}]", f"{points} is outside ±{limit}")

    for i, claim in enumerate(output.get("claims") or []):
        where = f"claims[{i}]"
        citations = claim.get("citations") or []
        r.checks_run += 1
        if not citations:
            issue("citation present", where, "the claim has no citation")
        cited_numbers: list[tuple[float, bool]] = []
        for j, c in enumerate(citations):
            r.checks_run += 1
            verdict = verify(c, sources)
            if verdict.ok:
                cited_numbers += [(v, p) for _, v, p in numbers_in(c["passage"])]
            else:
                issue("citation text", f"{where}/citations[{j}]", verdict.reason)
        for raw, value, pct in numbers_in(claim.get("text") or ""):
            r.checks_run += 1
            if _matches(value, pct, facts, cfg):
                continue
            if any(p == pct and abs(v - value) <= 1e-9 * max(1.0, abs(v)) for v, p in cited_numbers):
                issue("number", where, f"{raw} is in the cited passage but not in the data layer", "warn")
            else:
                issue("number", where, f"{raw} matches neither the data layer nor the cited passage")

    if news_window:
        start, end = news_window
        for i, item in enumerate(output.get("items") or []):
            r.checks_run += 1
            try:
                ok = start <= date.fromisoformat(str(item.get("date"))[:10]) <= end
            except ValueError:
                ok = False
            if not ok:
                issue("news date", f"items[{i}]", f"{item.get('date')} is not between {start} and {end}")
    return r
