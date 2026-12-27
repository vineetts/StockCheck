"""Citation verifier and Gate 2 code checks, including a seeded-error set (SPEC §11.3, §14.1.6)."""
import copy
from datetime import date

import pytest

from app.qa.agent_output import Fact, check, numbers_in
from app.qa.citations import Source, verify

PAGES = ("Chair\u2019s letter. Revenue grew 8% to $1,080 million,\nand we returned cash to share\u00adholders.",
         "Our largest customer accounts for 22% of revenue. We face \u201cintense\u201d compe-\ntition in every market.")
SOURCES = {"ar": Source("ar", "Annual report", PAGES)}
FACTS = [Fact("revenue", 1080e6), Fact("revenue growth", 0.08, "percent"), Fact("gross margin", 0.5, "percent"),
         Fact("net debt / EBITDA", 0.38, "multiple"), Fact("operating margin change", -0.031, "percent")]
SCHEMA = {"type": "object", "required": ["scores", "claims"], "properties": {
    "scores": {"type": "object"}, "claims": {"type": "array", "items": {
        "type": "object", "required": ["text", "citations"], "properties": {"text": {"type": "string"}, "citations": {"type": "array"}}}}}}
CITE = {"source_id": "ar", "page": 1, "passage": "Revenue grew 8% to $1,080 million"}
GOOD = {"scores": {"moat": 4.0, "management": None},
        "weight_adjustments": [{"area": "Moat", "points": -10}],
        "claims": [{"text": "Revenue rose 8% to $1.08bn in FY25.", "citations": [CITE]},
                   {"text": "Competition is intense.", "citations": [
                       {"source_id": "ar", "page": 2, "passage": 'We face "intense"  competition in every market'}]}],
        "items": [{"date": "2026-02-01"}]}
WINDOW = (date(2025, 12, 1), date(2026, 3, 4))


def gate(output, cfg):
    return check(output, SCHEMA, SOURCES, FACTS, cfg, WINDOW)


# ---------------------------------------------------------------- citations
@pytest.mark.parametrize("citation, ok", [
    (CITE, True),
    ({"source_id": "ar", "passage": "Revenue grew 8% to $1,080 million"}, True),            # no page given
    ({"source_id": "ar", "page": 1, "passage": "returned cash to shareholders"}, True),     # soft hyphen
    ({"source_id": "ar", "page": 1, "passage": "$1,080 million, and we returned cash"}, True),
    ({**CITE, "page": 2}, False), ({**CITE, "page": 3}, False), ({**CITE, "page": 0}, False), ({**CITE, "page": "1"}, False),
    ({**CITE, "source_id": "other"}, False), ({**CITE, "passage": "Revenue grew 9% to $1,080 million"}, False),
    ({**CITE, "passage": "REVENUE GREW 8% to $1,080 million"}, False), ({**CITE, "passage": "Revenue"}, False),
    ({}, False)])
def test_verify(citation, ok):
    verdict = verify(citation, SOURCES)
    assert verdict.ok is ok and bool(verdict.reason) is not ok


# ---------------------------------------------------------------- number extraction
@pytest.mark.parametrize("text, values", [
    ("Revenue of $1.08bn, up 8%", [(1.08e9, False), (8, True)]),
    ("A$1,080 million and US$5m", [(1080e6, False), (5e6, False)]),
    ("fell 3.1 percentage points", [(3.1, True)]),
    ("In 2024 and FY25, H1 and Q3, on 12 March 2025, page 14", []),
    ("trades at 15.5x earnings", [(15.5, False)]),
    ("the 10-K filed 2026-02-01", []),
    ("a $2,024 fee and 3 plants", [(2024, False), (3, False)])])
def test_numbers_in(text, values):
    assert [(pytest.approx(v), p) for _, v, p in numbers_in(text)] == values


# ---------------------------------------------------------------- gate
def test_good_output_passes(cfg):
    r = gate(GOOD, cfg)
    assert r.passed and not r.issues and r.checks_run > 8


def bad(path, value):
    out = copy.deepcopy(GOOD)
    target = out
    for p in path[:-1]:
        target = target[p]
    target[path[-1]] = value
    return out


SEEDED = {
    "missing field": ({"scores": {}}, "schema"),
    "wrong type": (bad(["claims"], "none"), "schema"),
    "score above 5": (bad(["scores", "moat"], 5.1), "score range"),
    "score below 0": (bad(["scores", "moat"], -1), "score range"),
    "score as text": (bad(["scores", "moat"], "high"), "score range"),
    "weight too large": (bad(["weight_adjustments", 0, "points"], 11), "weight adjustment"),
    "weight missing": (bad(["weight_adjustments", 0], {"area": "Moat"}), "weight adjustment"),
    "no citation": (bad(["claims", 0, "citations"], []), "citation present"),
    "invented passage": (bad(["claims", 0, "citations", 0, "passage"], "We have an unassailable position"), "citation text"),
    "altered passage": (bad(["claims", 0, "citations", 0, "passage"], "Revenue grew 18% to $1,080 million"), "citation text"),
    "wrong page": (bad(["claims", 0, "citations", 0, "page"], 2), "citation text"),
    "unknown source": (bad(["claims", 0, "citations", 0, "source_id"], "blog"), "citation text"),
    "wrong amount": (bad(["claims", 0, "text"], "Revenue rose 8% to $1.18bn."), "number"),
    "wrong scale": (bad(["claims", 0, "text"], "Revenue rose to $1,080 thousand."), "number"),
    "wrong percentage": (bad(["claims", 0, "text"], "Revenue rose 9%."), "number"),
    "percentage for a multiple": (bad(["claims", 0, "text"], "Net debt is 0.38% of EBITDA."), "number"),
    "old news": (bad(["items", 0, "date"], "2025-06-01"), "news date"),
    "future news": (bad(["items", 0, "date"], "2026-06-01"), "news date"),
    "undated news": (bad(["items", 0], {}), "news date"),
}


@pytest.mark.parametrize("name", SEEDED)
def test_seeded_errors_are_caught(cfg, name):
    output, expected = SEEDED[name]
    r = gate(output, cfg)
    assert not r.passed and expected in {i.check for i in r.issues if i.severity == "fail"}


@pytest.mark.parametrize("text", ["Gross margin is 50.4%.", "Revenue was 1,085 million dollars.", "Operating margin fell 3 pts.",
                                  "Net debt is 0.38x EBITDA.", "Growth was 8 per cent in 2025."])
def test_no_false_alarms(cfg, text):
    assert gate(bad(["claims", 0, "text"], text), cfg).passed


def test_number_from_the_cited_passage_is_a_warning(cfg):
    out = bad(["claims", 1], {"text": "One customer is 22% of revenue.", "citations": [
        {"source_id": "ar", "page": 2, "passage": "Our largest customer accounts for 22% of revenue"}]})
    r = gate(out, cfg)
    assert r.passed and [i.severity for i in r.issues] == ["warn"]


def test_failed_claims_are_identified(cfg):
    assert gate(bad(["claims", 1, "citations"], []), cfg).failed_claims() == {1}
