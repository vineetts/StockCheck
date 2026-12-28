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
    currency: str = ""              # e.g. "USD", for money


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
    r"(?<![\w.,])(?P<sign>[-+(]?)\s?(?P<ccy>[A-Z]{0,3}[$€£¥₹]\s?|[A-Z]{3}(?=\d))?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<pct>%|per ?cent\b|percentage points?\b|pts?\b)|\s?(?P<scale>thousand|million|billion|trillion|bn|mn|tn|[kmbt])\b"
    r"|(?P<mult>x|×)(?!\w))?", re.IGNORECASE)
_NOT_FIGURES = re.compile(
    r"\b(?:FY|CY|H[12]|Q[1-4]|page|section|note|item|phase|form|rule of)\s?-?\d+(?:-K|-Q)?\b|\b10-[KQ]\b"
    r"|\b\d{4}-\d{2}-\d{2}\b"
    r"|\b\d{1,2}\s(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*(?:\s\d{4})?\b"
    r"|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s\d{1,2}(?:,?\s\d{4})?\b", re.IGNORECASE)


_UNITS = r"(?:per ?cent|percent|percentage points?|points?|times|fold|thousand|million|billion|trillion)"
_WORDS = (r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty|forty|fifty|sixty|"
          r"seventy|eighty|ninety|(?:a )?hundred|half a|a quarter|a third)")
_IN_WORDS = re.compile(rf"\b(?:doubl|tripl|quadrupl|halv)(?:ed|es|ing)\b(?! down)|\b{_WORDS}(?:[- ]{_WORDS})*(?:[- ]{_UNITS}|fold)\b"
                       r"|\bby (?:a|one)[- ](?:half|third|quarter|fifth|tenth)\b", re.IGNORECASE)
_CODES = "USD|AUD|NZD|CAD|HKD|SGD|EUR|GBP|JPY|INR|CHF|SEK|NOK|DKK|CNY"
_SYMBOLS = {"€": {"EUR"}, "£": {"GBP"}, "¥": {"JPY", "CNY"}, "₹": {"INR"}, "US$": {"USD"}, "A$": {"AUD"}, "AU$": {"AUD"},
            "NZ$": {"NZD"}, "C$": {"CAD"}, "HK$": {"HKD"}, "S$": {"SGD"}, "$": {"USD", "AUD", "NZD", "CAD", "HKD", "SGD"}}
_NAMES = {"euro": {"EUR"}, "pounds": {"GBP"}, "yen": {"JPY"}, "rupee": {"INR"}, "franc": {"CHF"}}


@dataclass(frozen=True)
class Number:
    written: str
    value: float
    percent: bool
    start: int                      # position in the normalised text
    currencies: frozenset = frozenset()     # those the wording allows; empty when none is stated

    @property
    def end(self) -> int:
        return self.start + len(self.written)


def find_numbers(text: str) -> list[Number]:
    """Every figure in already-normalised text. Dates, years and labels such as FY25 are skipped."""
    out = []
    for m in _NUMBER.finditer(_NOT_FIGURES.sub(lambda x: " " * len(x.group()), text)):
        raw = m["num"].replace(",", "")
        value = float(raw)
        plain = not (m["pct"] or m["scale"] or m["mult"] or m["ccy"])
        if plain and "," not in m["num"] and re.fullmatch(r"(?:19|20)\d{2}", raw):
            continue
        if m["scale"]:
            value *= _SCALE[m["scale"].lower()]
        written = m.group().strip(" (")
        out.append(Number(written, value, bool(m["pct"]), m.start() + m.group().index(written),
                          _currencies(m["ccy"] or "", text[:m.start()], text[m.end():])))
    return out


def _currencies(prefix: str, before: str, after: str) -> frozenset:
    prefix = prefix.strip().upper()
    if prefix:
        return frozenset(_SYMBOLS.get(prefix) or _SYMBOLS.get(prefix[-1]) or {prefix})
    code = re.search(rf"\b({_CODES})\s?$", before) or re.match(rf"\s?({_CODES})\b", after)
    if code:
        return frozenset({code[1]})
    return frozenset(next((c for name, c in _NAMES.items() if re.match(rf"\s?{name}", after, re.IGNORECASE)), ()))


def numbers_in(text: str) -> list[tuple[str, float, bool]]:
    """(as written, value, is a percentage) for every figure in a text."""
    return [(n.written, n.value, n.percent) for n in find_numbers(normalise(text))]


_DOWN = r"fell|fall(?:s|en|ing)?|declin\w*|down|drop\w*|decreas\w*|shr[aiu]nk\w*|contract(?:ed|ing|s)|lower|lost|narrow(?:ed|er|ing)|slid"
_UP = r"rose|ris(?:e|es|en|ing)|gr[eo]w(?!th)\w*|up|increas\w*|expand\w*|higher|gain\w*|climb\w*|widen\w*|improv\w*"
_DIRECTION = re.compile(rf"\b(?:(?P<down>{_DOWN})|(?P<up>{_UP}))\b", re.IGNORECASE)
_CLAUSE = re.compile(r"[;.](?=\s|$)|\b(?:and|while|whereas|but)\b", re.IGNORECASE)
# Fields that identify or locate something, rather than state it.
_NOT_TEXT = {"source_id", "passage", "page", "url", "date", "source_title", "written", "fact", "id", "ticker",
             "category", "sentiment", "affects", "area"}
_NEGATIVE = re.compile(r"\b(?:loss(?:es)?|negative|minus|deficit|outflow|burn(?:ed|t|ing)?|net cash)\b", re.IGNORECASE)
_DENIED = re.compile(r"(?:\bnot|\bnever|\bhardly|n't)(?: (?:at|about|around|by|to))?\s*$", re.IGNORECASE)
_PRONOUN = re.compile(r"^\W*(?:it|this|that|they|these|those)\b", re.IGNORECASE)


def _clause(text: str, n: Number) -> tuple[int, int]:
    """Span of the clause stating the number. One that starts with "it" also takes in the clause before."""
    breaks = list(_CLAUSE.finditer(text))
    before = [m for m in breaks if m.end() <= n.start]
    start = before[-1].end() if before else 0
    end = min((m.start() for m in breaks if m.start() >= n.end), default=len(text))
    if before and before[-1].group() not in ";." and _PRONOUN.match(text[start:end]):
        start = before[-2].end() if len(before) > 1 else 0
    return start, end


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    fact: Fact
    full_name: bool


def _mentions(n: Number, text: str, facts: list[Fact]) -> list[Mention]:
    """Where the number's clause names a fact of the same kind as the number."""
    start, end = _clause(text, n)

    def find(words: str, fact: Fact, full_name: bool) -> list[Mention]:
        pattern = re.compile(rf"(?<!\w){re.escape(normalise(words))}(?!\w)(?! per\b)", re.IGNORECASE)
        return [Mention(m.start(), m.end(), fact, full_name) for m in pattern.finditer(text, start, end)]

    found = [m for f in facts for i, words in enumerate((f.name, *f.aliases)) for m in find(words, f, i == 0)]
    # "Operating margin change" does not name the operating margin.
    found = [m for m in found if not any(
        o.full_name and o.start <= m.start and m.end <= o.end and o.end - o.start > m.end - m.start for o in found)]
    found = [m for m in found if _same_kind(n, m.fact)]
    if n.percent:                   # "Revenue, up 8%" states revenue growth
        for f in facts:
            measure = re.sub(r" (?:growth|change)$", "", f.name)
            if f.change and measure != f.name:
                found += [m for m in find(measure, f, False) if _DIRECTION.search(text, m.end, min(end, n.end + 12))]
    return found


def _named(n: Number, text: str, facts: list[Fact]) -> list[Mention]:
    """The nearest mention before the number, or after it if there is none. Several facts can share the wording."""
    found = _mentions(n, text, facts)
    ends = [o.end for o in find_numbers(text)]
    # In "8% revenue growth, 50% gross margin" the first name already belongs to the first number.
    before = [m for m in found if m.start < n.start and not any(e <= m.start and not text[e:m.start].strip() for e in ends)]
    after = [m for m in found if m.start >= n.end]
    at = max(m.start for m in before) if before else min((m.start for m in after), default=None)
    return [m for m in before + after if m.start == at]


def _same_kind(n: Number, fact: Fact) -> bool:
    return n.percent == (fact.kind == "percent")


def _disagreement(n: Number, fact: Fact, text: str, facts: list[Fact], cfg: dict) -> str:
    """Why this number does not state this fact correctly, or ""."""
    g = cfg["agent_gate"]
    if not _same_kind(n, fact):
        return f"{n.written} is not the same kind of figure as {fact.name}"
    if _DENIED.search(text[:n.start]):
        return f"{n.written} is denied rather than stated"
    mention = next((m for m in _named(n, text, facts) if m.fact == fact), None)
    if not mention:
        return f"{n.written} is given as {fact.name}, but the text does not say so"
    if re.match(r" (?:per|a|each) share\b", text[n.end:], re.IGNORECASE) and "per share" not in fact.name.lower():
        return f"{n.written} is given per share, but {fact.name} is a total"
    if fact.currency and n.currencies and fact.currency not in n.currencies:
        return f"{n.written} is in the wrong currency, {fact.name} is in {fact.currency}"
    actual, tolerance = abs(fact.value), g["number_tolerance"] * abs(fact.value)
    if n.percent:
        actual, tolerance = actual * 100, g["percent_tolerance_pts"]
    if abs(n.value - actual) > tolerance + 1e-9:
        return f"{n.written} differs from {fact.name} in the data layer"
    if n.value and _stated_negative(n, mention, text) != (fact.value < 0):
        return f"{n.written} has the wrong sign or direction for {fact.name}"
    return ""


def _stated_negative(n: Number, mention: Mention, text: str) -> bool:
    """Reads only the words about this number: from its name, or from the previous number, up to the next one."""
    if n.written.startswith("-") or text[:n.start].endswith("("):
        return True
    start, end = _clause(text, n)
    others = find_numbers(text)
    if mention.start < n.start:
        start = mention.start
        if text[:start].lower().endswith("negative "):
            return True
    else:
        start = max([start, *(o.end for o in others if o.end <= n.start)])
    end = min([end, *(o.start for o in others if o.start >= n.end)])
    if _NEGATIVE.search(text, start, n.start) or re.match(rf" (?:net )?{_NEGATIVE.pattern}", text[n.end:end], re.IGNORECASE):
        return True
    # "Growth fell to 8%" gives the level reached, so "fell" is not the sign of the 8%.
    if not mention.fact.change or re.search(r"\bto\s?$", text[:n.start]):
        return False
    words = [m for m in _DIRECTION.finditer(text, start, end)
             if not (m.end() <= n.start and text.startswith(" than", m.end()))]      # "lower than last year at 8%"
    nearest = min(words, default=None, key=lambda m: min(abs(m.end() - n.start), abs(m.start() - n.end)))
    return bool(nearest and nearest["down"])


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
        titles = set()
        for j, c in enumerate(_citations(node)):
            r.checks_run += 1
            verdict = verify(c, sources)
            if verdict.ok:
                cited += [(v, p) for _, v, p in numbers_in(c["passage"])]
                titles.add(normalise(sources[c["source_id"]].title))
            else:
                issue("citation text", f"{where}/citations[{j}]", verdict.reason)
        if node.get("source_title") and normalise(str(node["source_title"])) not in titles:
            issue("source title", where, "the source title is not that of the cited source")
        named: dict[str, list] = {}
        for f in node.get("figures") or []:
            if isinstance(f, dict):
                named.setdefault(normalise(str(f.get("written") or "")), []).append(f.get("fact"))
        for text in map(normalise, _own_text(node)):
            for words in _IN_WORDS.finditer(text):
                issue("number", where or "output", f'"{words.group()}" must be written in figures so it can be checked')
            for n in find_numbers(text):
                r.checks_run += 1
                problem, severity = _check_number(n, text, named.get(n.written), cited, facts, by_name, cfg)
                if problem:
                    issue("number", where or "output", problem, severity)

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


def _check_number(n: Number, text: str, names: list | None, cited, facts, by_name, cfg) -> tuple[str, str]:
    """(problem or "", severity)."""
    if names:
        problems = [_disagreement(n, by_name[x], text, facts, cfg) if x in by_name else f"{x} is not in the data layer" for x in names]
        return ("" if "" in problems else problems[0]), "fail"
    if not any(p == n.percent and abs(v - n.value) <= 1e-9 * max(1.0, abs(v)) for v, p in cited):
        return f"{n.written} is tied to neither our data nor the cited passage", "fail"
    ours = _named(n, text, facts)
    if ours:
        return f"{n.written} seems to state {ours[0].fact.name}, so it must be listed in figures", "fail"
    return f"{n.written} is in the cited passage but not tied to our data", "warn"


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
