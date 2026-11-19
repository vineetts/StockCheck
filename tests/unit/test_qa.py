"""QA: citation verifier, number checks, Gate 1 and Gate 2 code checks (§11.2, §11.3)."""
import datetime as dt
import json


from app.qa import checks as QC
from app.qa.citations import Citation, Source, normalise, verify
from app.qa.gates import gate1, gate2_code_checks
from tests.fixtures import companies as F

REPORT = Source("ar2025", "Annual report 2025", pages={
    1: "Chair’s letter. We delivered “record” results this year.",
    2: "Revenue grew 12% to $1.2 billion. Our competitive posi-\ntion strengthened as customers stayed.",
    3: "Risk factors: competition from well-funded new entrants is our main risk.",
})
NEWS = Source("news1", "Acme wins contract", text="Acme Corp said on Monday it won a five-year contract.")
SOURCES = {"ar2025": REPORT, "news1": NEWS}


def test_normalise():
    assert normalise("  a’b  “c”\n\n d ") == 'a"b "c" d'
    assert normalise("posi-\ntion") == "position"
    assert normalise("ﬁnance") == "finance"  # ligature


def test_verify_page_citation():
    c = Citation("page_location", "Our competitive position strengthened", "ar2025", 2, 3)
    assert verify(c, SOURCES).status == "verified"
    c = Citation("page_location", "Our competitive position strengthened", "ar2025", 3, 4)
    assert verify(c, SOURCES).status == "not_found"  # right text, wrong page
    c = Citation("page_location", "We delivered 'record' results", "ar2025", 1, 2)
    assert verify(c, SOURCES).ok  # curly quotes normalised
    assert verify(Citation("page_location", "x", "ar2025", 9, 10), SOURCES).status == "bad_location"


def test_verify_char_and_unknown_and_web():
    assert verify(Citation("char_location", "won a five-year contract", "news1", 0, 50), SOURCES).ok
    assert verify(Citation("char_location", "lost the contract", "news1"), SOURCES).status == "not_found"
    assert verify(Citation("char_location", "x", "nope"), SOURCES).status == "unknown_source"
    assert verify(Citation("char_location", "  ", "news1"), SOURCES).status == "empty"
    w = Citation("web_search_result_location", "some text", url="https://example.com/a", source_id="https://example.com/a")
    assert verify(w, SOURCES).status == "unverifiable"


def test_citation_from_api_shapes():
    c = Citation.from_api({"type": "page_location", "cited_text": "t", "document_index": 0,
                           "start_page_number": 2, "end_page_number": 3}, ["ar2025"])
    assert (c.source_id, c.start, c.end) == ("ar2025", 2, 3)
    c = Citation.from_api({"type": "char_location", "cited_text": "t", "document_index": 1,
                           "start_char_index": 5, "end_char_index": 9})
    assert c.source_id == "1" and c.start == 5
    c = Citation.from_api({"type": "web_search_result_location", "cited_text": "t", "url": "https://x"})
    assert c.url == "https://x"


def test_extract_numbers():
    ms = {m.text: (m.value, m.kind) for m in QC.extract_numbers(
        "Revenue grew 12% to $1.2 billion in FY2025, margin up 1.5 pts; ND/EBITDA 2.1x; 3rd year; 2024.")}
    assert ms["12%"] == (0.12, "pct")
    assert ms["$1.2 billion"] == (1.2e9, "amount")
    assert ms["1.5 pts"] == (0.015, "pct")
    assert ms["2.1x"] == (2.1, "ratio")
    assert not any("2025" in t or "2024" == t or t.startswith("3") for t in ms)


def test_number_matching_tolerances(cfg):
    known = [QC.KnownNumber(0.121, "pct"), QC.KnownNumber(1.195e9, "amount"), QC.KnownNumber(2.1, "ratio")]
    assert not QC.unmatched_numbers("growth 12% on $1.2 billion, 2.1x", known, 0.01, 0.005)
    bad = QC.unmatched_numbers("growth 15% on $1.3 billion", known, 0.01, 0.005)
    assert [b.text for b in bad] == ["15%", "$1.3 billion"]
    assert not QC.unmatched_numbers("growth 15%", known, 0.01, 0.005, allowed_text="up 15% in Asia")


def test_gate1_pass_block_and_stale():
    g = gate1(F.capital_return(), None)
    assert g.outcome == "pass" and g.passed
    g = gate1(F.no_price(), None)
    assert g.blocked and "price" in g.block_reasons[0].lower()
    co = F.capital_return()
    co.shares = F.na("shares", "missing")
    assert gate1(co, None).blocked
    co = F.make_company("NOIS", rows={"cash": [1, 1]})
    assert gate1(co, None).blocked
    co = F.capital_return()
    co.sources[0].fetched_at = "2026-01-01T00:00:00+00:00"
    co.sources[0].ttl_s = 60
    g = gate1(co, None, now=dt.datetime(2026, 10, 29, tzinfo=dt.timezone.utc))
    assert g.outcome == "warning" and g.warnings[0].code == "stale"


def claim(cid="c1", text="Customers stayed.", cites=None, **kw):
    return {"id": cid, "text": text, "citations": cites if cites is not None else [
        {"type": "page_location", "cited_text": "customers stayed", "source_id": "ar2025", "start": 2, "end": 3}], **kw}


KNOWN = [QC.KnownNumber(0.12, "pct", "revenue growth"), QC.KnownNumber(1.2e9, "amount", "revenue")]


def g2(claims, attempt=0, cfg=None, **kw):
    from app.config import load_config
    return gate2_code_checks({"agent": "report_analyst", "claims": claims}, SOURCES, KNOWN, cfg or load_config(),
                             attempt=attempt, **kw)


def test_gate2_passes_clean_output():
    r = g2([claim(text="Revenue grew 12% to $1.2 billion.", score=4.0, affects_score=True,
                  cites=[{"type": "page_location", "cited_text": "Revenue grew 12% to $1.2 billion",
                          "source_id": "ar2025", "start": 2, "end": 3}])])
    assert r.outcome == "pass" and len(r.kept_claims) == 1


def test_gate2_schema_invalid_then_removed():
    from app.config import load_config
    cfg = load_config()
    r = gate2_code_checks("{not json", SOURCES, KNOWN, cfg)
    assert r.outcome == "fix" and r.needs_retry
    r = gate2_code_checks({"claims": "nope"}, SOURCES, KNOWN, cfg, attempt=2)
    assert r.outcome == "remove" and r.kept_claims == []


def test_gate2_fix_then_remove_then_block():
    bad = claim(cites=[{"type": "page_location", "cited_text": "invented passage", "source_id": "ar2025",
                        "start": 2, "end": 3}])
    r = g2([bad])
    assert r.outcome == "fix" and "invented" not in r.feedback() and "citation failed" in r.feedback()
    assert g2([bad], attempt=2).outcome == "remove"
    bad["affects_score"] = True
    assert g2([bad], attempt=2).outcome == "block"  # corrupted citation behind a score


def test_gate2_ranges_numbers_dates():
    r = g2([claim(score=6.5)], attempt=2)
    assert r.verdicts["c1"].issues[0].code == "score_range"
    r = g2([claim(weight_adjustment={"area": "Moat", "delta": 15})], attempt=2)
    assert r.verdicts["c1"].issues[0].code == "weight_range"
    r = g2([claim(text="Customers stayed and revenue grew 30%.")], attempt=2)
    assert r.verdicts["c1"].issues[0].code == "number_mismatch"
    window = (dt.date(2026, 8, 1), dt.date(2026, 10, 29))
    r = g2([claim(date="2025-01-01")], attempt=2, window=window)
    assert r.verdicts["c1"].issues[0].code == "date_window"
    r = g2([claim(cites=[])], attempt=2)
    assert r.verdicts["c1"].issues[0].code == "no_citation" and r.kept_claims == []


def test_gate2_keeps_good_claims_when_one_is_removed():
    r = g2([claim("good"), claim("bad", cites=[])], attempt=2)
    assert [c.id for c in r.kept_claims] == ["good"]
    assert r.outcome == "remove"


def test_gate2_accepts_json_string():
    r = gate2_code_checks(json.dumps({"agent": "x", "claims": [claim()]}), SOURCES, KNOWN,
                          __import__("app.config", fromlist=["load_config"]).load_config())
    assert r.outcome == "pass"
