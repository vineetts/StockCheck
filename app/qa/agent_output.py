"""Gate 2, code checks only: agent output is checked before any AI review (SPEC §11.3).

No agents exist yet (Phase 3). An agent output is a dict described by a JSON schema. The
gate walks all of it, so text cannot escape by sitting outside `claims`:
- `claims`, news `items` and `weight_adjustments` each need `citations`, a list of
  `{source_id, passage, page?}`;
- any object holding text lists its numbers in `figures`, as `{written, fact}`, naming the
  data-layer fact each one states. The number is compared with that fact only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

import jsonschema

from app.core.weights import AREAS
from app.qa.citations import Source, normalise, verify


@dataclass(frozen=True)
class Fact:
    """A data-layer value. `kind` is "money", "percent" (as a fraction), "multiple" or "count"."""
    name: str
    value: float
    kind: str = "money"
    aliases: tuple[str, ...] = ()   # other wordings, e.g. "revenue rose" for revenue growth
    change: bool = False            # a rise or fall, so its direction must be stated correctly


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

    def failed(self, kind: str = "claims") -> set[int]:
        """Indexes of the claims (or items, or weight_adjustments) to fix or drop."""
        return {int(m[1]) for i in self.issues if i.severity == "fail" and (m := re.match(rf"{kind}\[(\d+)\]", i.where))}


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


_DOWN = r"fell|fall(?:s|en|ing)?|declin\w*|down|drop\w*|decreas\w*|shr[aiu]nk\w*|contract(?:ed|ing|s)|lower|lost|narrow(?:ed|er|ing)|slid"
_UP = r"rose|ris(?:e|es|en|ing)|gr[eo]w\w*|up|increas\w*|expand\w*|higher|gain\w*|climb\w*|widen\w*|improv\w*"
_DIRECTION = re.compile(rf"\b(?:(?P<down>{_DOWN})|(?P<up>{_UP}))\b", re.IGNORECASE)
_CLAUSE = re.compile(r"[;.](?=\s|$)|\b(?:and|while|whereas|but)\b", re.IGNORECASE)
# Fields that identify or locate something, rather than state it.
_NOT_TEXT = {"source_id", "passage", "page", "url", "date", "source_title", "title", "written", "fact", "id", "ticker",
             "category", "sentiment", "affects", "area"}


def _clause(text: str, written: str) -> str:
    """The part of the text that states this number."""
    at = text.find(written)
    start = max((m.end() for m in _CLAUSE.finditer(text) if m.end() <= at), default=0)
    end = min((m.start() for m in _CLAUSE.finditer(text) if m.start() >= at + len(written)), default=len(text))
    return text[start:end]


def _disagreement(written: str, value: float, percent: bool, fact: Fact, text: str, cfg: dict) -> str:
    """Why this number does not state this fact correctly, or ""."""
    g = cfg["agent_gate"]
    if percent != (fact.kind == "percent"):
        return f"{written} is not the same kind of figure as {fact.name}"
    clause = _clause(text, written)
    if not any(normalise(n).lower() in clause.lower() for n in (fact.name, *fact.aliases)):
        return f"{written} is given as {fact.name}, but the text does not say so"
    actual, tolerance = abs(fact.value), g["number_tolerance"] * abs(fact.value)
    if percent:
        actual, tolerance = actual * 100, g["percent_tolerance_pts"]
    if abs(value - actual) > tolerance + 1e-9:
        return f"{written} differs from {fact.name} in the data layer"
    negative = written.startswith("-")
    if fact.change and not negative:
        words = list(_DIRECTION.finditer(clause))
        at = clause.find(written)
        nearest = min(words, key=lambda m: min(abs(m.end() - at), abs(m.start() - at - len(written))), default=None)
        negative = bool(nearest and nearest["down"])
    if (fact.change or negative) and negative != (fact.value < 0) and value:
        return f"{written} has the wrong direction for {fact.name}"
    return ""


def _nodes(value, where: str = ""):
    """Every object in the output with its path, outermost first."""
    if isinstance(value, dict):
        yield where, value
        for k, v in value.items():
            if k not in ("citations", "citation", "figures"):
                yield from _nodes(v, f"{where}/{k}" if where else k)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _nodes(v, f"{where}[{i}]")


def _own_text(node: dict) -> list[str]:
    out = []
    for k, v in node.items():
        if k not in _NOT_TEXT and k not in ("citations", "citation", "figures"):
            out += [v] if isinstance(v, str) else [x for x in v if isinstance(x, str)] if isinstance(v, list) else []
    return out


def _citations(node: dict) -> list[dict]:
    found = node.get("citations") or node.get("citation") or []
    return [c if isinstance(c, dict) else {} for c in (found if isinstance(found, list) else [found])]


def check(output: dict, schema: dict, sources: dict[str, Source], facts: list[Fact], cfg: dict,
          news_window: tuple[date, date] | None = None) -> GateResult:
    r, by_name = GateResult(), {f.name: f for f in facts}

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
        if value is not None and (not _is_number(value) or not 0 <= value <= 5):
            issue("score range", f"scores/{name}", f"{value} is outside 0 to 5")
    _weight_adjustments(output.get("weight_adjustments") or [], cfg, r, issue)

    for kind in ("claims", "items", "weight_adjustments"):
        for i, node in enumerate(output.get(kind) or []):
            r.checks_run += 1
            if not isinstance(node, dict) or not _citations(node):
                issue("citation present", f"{kind}[{i}]", "there is no citation")

    for where, node in _nodes(output):
        cited: list[tuple[float, bool]] = []
        for j, c in enumerate(_citations(node)):
            r.checks_run += 1
            verdict = verify(c, sources)
            if verdict.ok:
                cited += [(v, p) for _, v, p in numbers_in(c["passage"])]
            else:
                issue("citation text", f"{where}/citations[{j}]", verdict.reason)
        named = {normalise(str(f.get("written") or "")): f.get("fact") for f in node.get("figures") or [] if isinstance(f, dict)}
        for text in map(normalise, _own_text(node)):
            for written, value, percent in numbers_in(text):
                r.checks_run += 1
                name = named.get(written)
                if name is not None:
                    problem = (_disagreement(written, value, percent, by_name[name], text, cfg) if name in by_name
                               else f"{name} is not in the data layer")
                    if problem:
                        issue("number", where or "output", problem)
                elif any(p == percent and abs(v - value) <= 1e-9 * max(1.0, abs(v)) for v, p in cited):
                    issue("number", where or "output", f"{written} is in the cited passage but not tied to our data", "warn")
                else:
                    issue("number", where or "output", f"{written} is tied to neither our data nor the cited passage")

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


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _weight_adjustments(adjustments: list, cfg: dict, r: GateResult, issue) -> None:
    """Known area, stated reason, and within the limit both singly and per area (SPEC §6.9.2)."""
    limit, totals = cfg["agent_gate"]["max_weight_adjustment"], {}
    for i, adj in enumerate(adjustments):
        r.checks_run += 1
        where, area, points = f"weight_adjustments[{i}]", adj.get("area"), adj.get("points")
        if area not in AREAS:
            issue("weight adjustment", where, f"{area} is not a scored area")
        if not str(adj.get("reason") or "").strip():
            issue("weight adjustment", where, "no reason is given")
        if not _is_number(points) or not abs(points) <= limit:
            issue("weight adjustment", where, f"{points} is outside ±{limit}")
            continue
        totals[area] = totals.get(area, 0) + points
        if abs(totals[area]) > limit:
            issue("weight adjustment", where, f"adjustments to {area} add up to {totals[area]:+g}, outside ±{limit}")
