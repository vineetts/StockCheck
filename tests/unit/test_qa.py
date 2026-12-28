"""Citation verifier and Gate 2 code checks, including a seeded-error set (SPEC §11.3, §14.1.6)."""
import copy
from datetime import date

import pytest

from app.qa.agent_output import Fact, check, numbers_in
from app.qa.citations import Source, verify

PAGES = ("Chair\u2019s letter. Revenue grew 8% to $1,080 million,\nand we returned cash to share\u00adholders.",
         "Our largest customer accounts for 22% of revenue. We face \u201cintense\u201d compe-\ntition in every market.")
SOURCES = {"ar": Source("ar", "Annual report", PAGES)}
FACTS = [Fact("revenue", 1080e6, currency="USD"), Fact("gross margin", 0.5, "percent"),
         Fact("revenue growth", 0.08, "percent", ("revenue rose", "revenue grew", "revenue fell", "growth"), change=True),
         Fact("net debt / EBITDA", 0.38, "multiple", ("net debt",)),
         Fact("operating margin change", -0.031, "percent", ("operating margin moved", "operating margin rose", "operating margin fell"), change=True),
         Fact("net income", -50e6, currency="USD"), Fact("operating margin", -0.08, "percent")]
SCHEMA = {"type": "object", "required": ["scores", "claims"], "properties": {
    "scores": {"type": "object"}, "claims": {"type": "array", "items": {
        "type": "object", "required": ["text", "citations"], "properties": {"text": {"type": "string"}, "citations": {"type": "array"}}}}}}
CITE = {"source_id": "ar", "page": 1, "passage": "Revenue grew 8% to $1,080 million"}
GOOD = {"scores": {"moat": 4.0, "management": None},
        "summary": "Revenue rose 8%.", "figures": [{"written": "8%", "fact": "revenue growth"}],
        "weight_adjustments": [{"area": "Moat", "points": -10, "reason": "Competition is the top risk", "citations": [CITE]}],
        "claims": [{"text": "Revenue rose 8% to $1.08bn in FY25.", "citations": [CITE],
                    "figures": [{"written": "8%", "fact": "revenue growth"}, {"written": "$1.08bn", "fact": "revenue"}]},
                   {"text": "Competition is intense.", "citations": [
                       {"source_id": "ar", "page": 2, "passage": 'We face "intense"  competition in every market'}]}],
        "items": [{"date": "2026-02-01", "summary": "Results were released", "citation": CITE}]}
WINDOW = (date(2025, 12, 1), date(2026, 3, 4))


def claim(text, **figures):
    """GOOD with its first claim replaced. figures: written=fact pairs."""
    out = copy.deepcopy(GOOD)
    out["claims"][0] = {"text": text, "citations": [CITE], "figures": [{"written": w, "fact": f} for w, f in figures.items()]}
    return out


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
    "two adjustments over the area limit": ({**GOOD, "weight_adjustments": [{**GOOD["weight_adjustments"][0], "points": 8}] * 2}, "weight adjustment"),
    "unknown area": (bad(["weight_adjustments", 0, "area"], "Vibes"), "weight adjustment"),
    "adjustment without a reason": (bad(["weight_adjustments", 0, "reason"], " "), "weight adjustment"),
    "adjustment without a source": (bad(["weight_adjustments", 0, "citations"], []), "citation present"),
    "wrong amount": (claim("Revenue was $1.18bn.", **{"$1.18bn": "revenue"}), "number"),
    "wrong scale": (claim("Revenue was $1,080 thousand.", **{"$1,080 thousand": "revenue"}), "number"),
    "wrong percentage": (claim("Revenue rose 9%.", **{"9%": "revenue growth"}), "number"),
    "percentage for a multiple": (claim("Net debt is 0.38% of EBITDA.", **{"0.38%": "net debt / EBITDA"}), "number"),
    "number with no fact": (claim("Revenue rose 7%."), "number"),
    "unknown fact": (claim("Churn is 8%.", **{"8%": "churn"}), "number"),
    "true number, wrong metric": (claim("Gross margin is 8%.", **{"8%": "gross margin"}), "number"),
    "true number, mislabelled": (claim("Gross margin is 8%.", **{"8%": "revenue growth"}), "number"),
    "two metrics swapped": (claim("Gross margin is 8% and revenue growth is 50%.",
                                  **{"8%": "revenue growth", "50%": "gross margin"}), "number"),
    "wrong direction": (claim("Revenue fell 8%.", **{"8%": "revenue growth"}), "number"),
    "fall called a rise": (claim("Operating margin rose 3.1 pts.", **{"3.1 pts": "operating margin change"}), "number"),
    "true number elsewhere, not listed": (claim("Gross margin is 8%."), "number"),
    "repeated number, second one wrong": (claim("Revenue grew 8%. Gross margin is 8%.", **{"8%": "revenue growth"}), "number"),
    "loss given as a profit": (claim("Net income was $50 million.", **{"$50 million": "net income"}), "number"),
    "negative margin given as positive": (claim("Operating margin is 8%.", **{"8%": "operating margin"}), "number"),
    "wrong currency symbol": (claim("Revenue was €1,080 million.", **{"€1,080 million": "revenue"}), "number"),
    "wrong currency code": (claim("Revenue was AUD 1,080 million.", **{"1,080 million": "revenue"}), "number"),
    "attached currency code": (claim("Revenue was EUR9,000 million."), "number"),
    "numbers in words": (claim("Revenue grew twenty percent."), "number"),
    "swapped figures": (claim("Gross margin is 8%, revenue growth is 50%.", **{"8%": "revenue growth", "50%": "gross margin"}), "number"),
    "another fact named nearer": (claim("Gross margin is 8%, helped by revenue growth.", **{"8%": "revenue growth"}), "number"),
    "swapped, names after the numbers": (claim("It has 50% revenue growth, 8% gross margin.", **{"8%": "revenue growth", "50%": "gross margin"}), "number"),
    "negative growth stated": (claim("Revenue growth was negative 8%.", **{"8%": "revenue growth"}), "number"),
    "total given per share": (claim("Revenue was $1.08bn per share.", **{"$1.08bn": "revenue"}), "number"),
    "tenfold": (claim("Revenue rose tenfold."), "number"),
    "by a fifth": (claim("Revenue grew by a fifth."), "number"),
    "denied number": (claim("Revenue growth is not 8%.", **{"8%": "revenue growth"}), "number"),
    "doubled": (claim("Revenue doubled."), "number"),
    "wrong number in a news title": (bad(["items", 0, "title"], "Profit up 700%"), "number"),
    "invented source title": (bad(["items", 0, "source_title"], "Profit up 700%"), "source title"),
    "fact named only in an earlier sentence": (claim("Revenue growth was strong. Costs were 8%.", **{"8%": "revenue growth"}), "number"),
    "wrong number in the summary": (bad(["summary"], "Revenue rose 95% to $9bn."), "number"),
    "news with an invented citation": (bad(["items", 0, "citation", "passage"], "The company was fined heavily"), "citation text"),
    "news without a citation": (bad(["items", 0, "citation"], None), "citation present"),
    "wrong number in news": (bad(["items", 0, "summary"], "Revenue was $9bn"), "number"),
    "old news": (bad(["items", 0, "date"], "2025-06-01"), "news date"),
    "future news": (bad(["items", 0, "date"], "2026-06-01"), "news date"),
    "undated news": (bad(["items", 0], {}), "news date"),
}


@pytest.mark.parametrize("name", SEEDED)
def test_seeded_errors_are_caught(cfg, name):
    output, expected = SEEDED[name]
    r = gate(output, cfg)
    assert not r.passed and expected in {i.check for i in r.issues if i.severity == "fail"}


@pytest.mark.parametrize("text, written, fact", [
    ("Gross margin is 50.4%.", "50.4%", "gross margin"), ("Revenue was 1,085 million dollars.", "1,085 million", "revenue"),
    ("Operating margin fell 3 pts.", "3 pts", "operating margin change"), ("Net debt is 0.38x EBITDA.", "0.38x", "net debt / EBITDA"),
    ("Growth was 8 per cent in 2025.", "8 per cent", "revenue growth"),
    ("Costs fell and revenue grew 8%.", "8%", "revenue growth"),
    ("Revenue growth slowed, and growth fell to 8%.", "8%", "revenue growth"),
    ("Costs were flat and it was good that revenue grew 8% despite lower prices.", "8%", "revenue growth"),
    ("Net income was a loss of US$50 million.", "US$50 million", "net income"),
    ("Net income was -$50 million.", "-$50 million", "net income"), ("Operating margin was negative 8%.", "8%", "operating margin"),
    ("Operating margin change was -3.1%.", "-3.1%", "operating margin change")])
def test_no_false_alarms(cfg, text, written, fact):
    r = gate(claim(text, **{written: fact}), cfg)
    assert r.passed, r.issues


def test_it_refers_back_within_the_sentence(cfg):
    listed = {"$1.08bn": "revenue", "8%": "revenue growth"}
    assert gate(claim("Revenue was $1.08bn and it rose 8%.", **listed), cfg).passed
    assert not gate(claim("Revenue was $1.08bn and it fell 8%.", **listed), cfg).passed
    assert not gate(claim("Revenue per store was $1.08bn and it rose 8%.", **listed), cfg).passed


@pytest.mark.parametrize("text, listed", [
    ("Revenue was $1.08bn, with net income at a loss of $50m.", {"$1.08bn": "revenue", "$50m": "net income"}),
    ("It has 8% revenue growth, 50% gross margin.", {"8%": "revenue growth", "50%": "gross margin"}),
    ("Gross margin is 50% despite heavy losses.", {"50%": "gross margin"}),
    ("Despite heavy losses, gross margin is 50%.", {"50%": "gross margin"}),
    ("Revenue, up 8%, reached USD 1,080 million.", {"8%": "revenue growth", "1,080 million": "revenue"}),
    ("Revenue growth was lower than last year at 8%.", {"8%": "revenue growth"}),
    ("Management doubled down on pricing.", {})])
def test_true_statements_pass(cfg, text, listed):
    assert not gate(claim(text, **listed), cfg).issues


def test_number_from_the_cited_passage_is_a_warning(cfg):
    out = bad(["claims", 1], {"text": "One customer is 22% of revenue.", "citations": [
        {"source_id": "ar", "page": 2, "passage": "Our largest customer accounts for 22% of revenue"}]})
    r = gate(out, cfg)
    assert r.passed and [i.severity for i in r.issues] == ["warn"]


def test_failed_claims_are_identified(cfg):
    assert gate(bad(["claims", 1, "citations"], []), cfg).failed() == {1}
    assert gate(bad(["items", 0, "citation"], None), cfg).failed("items") == {0}
