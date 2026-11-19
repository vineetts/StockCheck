"""Seeded-error set for the deterministic Gate 2 checks (§14.1.6 target: catch ≥ 95%)
plus clean cases for the false-alarm rate (target ≤ 10%). The AI gatekeeper part arrives in Phase 3."""
from app.config import load_config
from app.qa import checks as QC
from app.qa.citations import Source
from app.qa.gates import gate2_code_checks

DOCS = {
    "ar": Source("ar", pages={
        1: "Revenue increased 8% to A$2.4 billion, driven by volume growth in Australia.",
        2: "Net debt to EBITDA was 1.8x at year end. We refinanced our 2027 bonds.",
        3: "Our largest customer accounted for 24% of revenue.",
        4: "The board declared a final dividend, fully franked.",
    }),
    "news": Source("news", text="The company announced a A$500 million buyback on 3 October 2026."),
}
KNOWN = [QC.KnownNumber(0.08, "pct"), QC.KnownNumber(2.4e9, "amount"), QC.KnownNumber(1.8, "ratio"),
         QC.KnownNumber(0.24, "pct"), QC.KnownNumber(500e6, "amount")]


def c(text, cited, src="ar", page=1, **kw):
    cite = {"type": "page_location" if src == "ar" else "char_location", "cited_text": cited, "source_id": src}
    if src == "ar":
        cite.update(start=page, end=page + 1)
    return {"id": "x", "text": text, "citations": [cite], **kw}


SEEDED = [  # each must be caught
    c("Revenue grew 8%.", "Revenue increased 9% to A$2.4 billion"),                    # fake citation text
    c("Revenue grew 8%.", "Revenue increased 8% to A$2.4 billion", page=2),            # wrong page
    c("Revenue grew 12%.", "Revenue increased 8% to A$2.4 billion"),                   # wrong number
    c("Revenue reached A$3.1 billion.", "Revenue increased 8% to A$2.4 billion"),      # wrong amount
    c("Leverage is 2.5x.", "Net debt to EBITDA was 1.8x at year end", page=2),         # wrong ratio
    c("Top customer is 35% of revenue.", "Our largest customer accounted for 24%", page=3),
    c("Strong moat.", "Our moat is the widest in the industry"),                       # invented quote
    c("Buyback announced.", "A$900 million buyback", src="news"),                      # fake news quote
    {"id": "x", "text": "Management is excellent.", "citations": []},                   # no citation
    c("Moat rating.", "Revenue increased 8%", score=7),                                # score out of range
    c("Refinancing risk.", "We refinanced our 2027 bonds", page=2,
      weight_adjustment={"area": "Balance sheet", "delta": 20}),                       # adjustment > ±10
    c("Customer concentration.", "accounted for 24% of revenue", page=9),              # page outside doc
    c("Dividend.", "fully franked", src="missing_doc"),                                # unknown source
    c("Buyback.", "A$500 million buyback", src="news", date="2025-01-01"),             # date outside window
    c("Volume grew 15% in Australia.", "driven by volume growth in Australia"),        # number not in data/citation
    c("Dividend of 120 cents.", "The board declared a final dividend"),                # invented figure
    c("Net debt fell to A$4.2 billion.", "Net debt to EBITDA was 1.8x", page=2),       # invented figure
    c("Revenue grew 8%.", ""),                                                         # empty citation
    c("Margins rose 3 pts.", "Revenue increased 8% to A$2.4 billion"),                 # invented pts
    c("Leverage 1.8x.", "Net debt to EBITDA was 1.9x at year end", page=2),            # altered quote
]
CLEAN = [
    c("Revenue grew 8% to A$2.4 billion.", "Revenue increased 8% to A$2.4 billion"),
    c("Net debt to EBITDA was 1.8x.", "Net debt to EBITDA was 1.8x at year end", page=2),
    c("The largest customer is 24% of revenue.", "Our largest customer accounted for 24% of revenue", page=3),
    c("The dividend is fully franked.", "declared a final dividend, fully franked", page=4),
    c("A A$500 million buyback was announced.", "announced a A$500 million buyback", src="news", date="2026-10-03"),
    c("Refinancing completed.", "We refinanced our 2027 bonds", page=2,
      weight_adjustment={"area": "Balance sheet", "delta": 5}),
    c("Moat looks solid.", "driven by volume growth in Australia", score=3.5),
    c("Growth came from volume.", "driven by  volume\ngrowth in Australia"),            # whitespace differences
]


def outcome(claim):
    import datetime as dt
    return gate2_code_checks({"agent": "seeded", "claims": [claim]}, DOCS, KNOWN, load_config(), attempt=2,
                             window=(dt.date(2026, 8, 1), dt.date(2026, 10, 29))).outcome


def test_seeded_errors_caught():
    caught = [i for i, cl in enumerate(SEEDED) if outcome(cl) in ("remove", "block")]
    rate = len(caught) / len(SEEDED)
    missed = [i for i in range(len(SEEDED)) if i not in caught]
    assert rate >= 0.95, f"caught {rate:.0%}, missed seeds {missed}"


def test_false_alarm_rate():
    alarms = [i for i, cl in enumerate(CLEAN) if outcome(cl) != "pass"]
    assert len(alarms) / len(CLEAN) <= 0.10, f"false alarms on clean cases {alarms}"
