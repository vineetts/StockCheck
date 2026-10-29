"""Deterministic QA helpers (SPEC §11.3): numbers in agent text must match the data layer."""
from __future__ import annotations

import re
from dataclasses import dataclass

_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9,
          "billion": 1e9, "t": 1e12, "tn": 1e12, "trillion": 1e12}

_NUM_RE = re.compile(
    r"(?<![\w.])(?P<cur>(?:[A-Z]{1,3})?[$€£¥])?\s?(?P<num>-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)"
    r"(?:\s?(?P<unit>%|per\s?cent|percent|pts|pt|points|percentage points|pp|x|×|times|"
    r"thousand|million|billion|trillion|mn|bn|tn|k|m|b|t)(?![a-zA-Z]))?",
    re.IGNORECASE)
_DATE_CONTEXT = re.compile(r"\b(FY|H[12]|Q[1-4]|CY|FY')\s?$", re.IGNORECASE)


@dataclass
class Mention:
    text: str
    value: float  # percentages as fractions, amounts in units, ratios as-is
    kind: str  # pct | amount | ratio | number


@dataclass
class KnownNumber:
    value: float
    kind: str  # pct | amount | ratio | number
    label: str = ""


def extract_numbers(text: str) -> list[Mention]:
    """Numbers stated in free text. Years, quarter/period labels and ordinals are skipped."""
    out = []
    for mt in _NUM_RE.finditer(text or ""):
        raw = mt.group("num")
        unit = (mt.group("unit") or "").lower().replace(" ", "")
        start = mt.start("num")
        prefix = text[max(0, start - 4):start]
        after = text[mt.end():mt.end() + 2]
        if _DATE_CONTEXT.search(prefix):
            continue
        if re.match(r"(st|nd|rd|th)\b", after, re.IGNORECASE) and not unit:
            continue
        val = float(raw.replace(",", ""))
        if not unit and not mt.group("cur") and "." not in raw and "," not in raw and 1900 <= val <= 2100:
            continue  # a year
        if unit in ("%", "percent"):
            out.append(Mention(mt.group(0).strip(), val / 100, "pct"))
        elif unit in ("pts", "pt", "points", "percentagepoints", "pp"):
            out.append(Mention(mt.group(0).strip(), val / 100, "pct"))
        elif unit in ("x", "×", "times"):
            out.append(Mention(mt.group(0).strip(), val, "ratio"))
        elif unit in _SCALE:
            out.append(Mention(mt.group(0).strip(), val * _SCALE[unit], "amount"))
        elif mt.group("cur"):
            out.append(Mention(mt.group(0).strip(), val, "amount"))
        else:
            out.append(Mention(mt.group(0).strip(), val, "number"))
    return out


def matches(m: Mention, known: KnownNumber, rel_tol: float, pct_tol: float) -> bool:
    if m.kind == "pct" or known.kind == "pct":
        if m.kind != known.kind:
            return False
        return abs(m.value - known.value) <= pct_tol + 1e-12
    if known.value == 0:
        return abs(m.value) <= 1e-9
    if m.kind in ("amount", "number") and known.kind in ("amount", "number"):
        return abs(m.value - known.value) / abs(known.value) <= rel_tol + 1e-12
    if m.kind == known.kind:
        return abs(m.value - known.value) / abs(known.value) <= rel_tol + 1e-12
    return False


def unmatched_numbers(text: str, known: list[KnownNumber], rel_tol: float, pct_tol: float,
                      allowed_text: str = "") -> list[Mention]:
    """Mentions in `text` that match neither the data layer nor (optionally) a number stated in
    `allowed_text` (the claim's own verified cited passage)."""
    allowed = extract_numbers(allowed_text) if allowed_text else []
    allowed_known = [KnownNumber(a.value, a.kind, "cited passage") for a in allowed]
    bad = []
    for mention in extract_numbers(text):
        if any(matches(mention, k, rel_tol, pct_tol) for k in known):
            continue
        if any(matches(mention, k, 1e-9, 1e-9) for k in allowed_known):
            continue
        bad.append(mention)
    return bad
