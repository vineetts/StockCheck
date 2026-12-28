"""Citation verifier: is the cited passage really in the source? (SPEC §11.3, §12)"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u201c": '"', "\u201d": '"',
                         "\u201e": '"', "\u00ab": '"', "\u00bb": '"', "\u2010": "-", "\u2011": "-", "\u2012": "-",
                         "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u00ad": None, "\u200b": None, "\ufeff": None})
MIN_PASSAGE = 12                    # shorter passages match by accident


@dataclass(frozen=True)
class Source:
    """A source document. `pages` holds the text of each page; web results have one."""
    id: str
    title: str
    pages: tuple[str, ...]
    url: str = ""
    date: str = ""                  # ISO date, when known


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str = ""


def normalise(text: str) -> str:
    """Unify quotes, dashes, ligatures and whitespace. Words and numbers are untouched."""
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES)
    text = re.sub(r"(?<=[a-z])-\s*\n\s*(?=[a-z])", "", text)         # words hyphenated across lines
    return re.sub(r"\s+", " ", text).strip()


def verify(citation: dict, sources: dict[str, Source]) -> Verdict:
    """`citation` is {source_id, passage, page?}. Page numbers start at 1."""
    source = sources.get(citation.get("source_id") or "")
    if source is None:
        return Verdict(False, "the cited source was not provided to the agent")
    passage = normalise(citation.get("passage") or "")
    if len(passage) < MIN_PASSAGE:
        return Verdict(False, "the cited passage is missing or too short to check")
    page = citation.get("page")
    if page is None:
        found = any(passage in normalise(p) for p in source.pages) or passage in normalise("\n".join(source.pages))
        return Verdict(found, "" if found else "the passage does not appear in the source")
    if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= len(source.pages):
        return Verdict(False, f"the source has no page {page}")
    if passage in normalise(source.pages[page - 1]):
        return Verdict(True)
    return Verdict(False, f"the passage does not appear on page {page}")
