"""Citation verifier (SPEC §11.3, §12.2): every cited passage must be found verbatim in its
source after whitespace and quote normalisation; PDF citations are checked against the cited
page(s) only.

Citation shapes follow the Anthropic Citations API: `char_location` (start/end char index,
0-based, end exclusive), `page_location` (start/end page number, 1-based, end exclusive),
`content_block_location` (start/end block index, 0-based, end exclusive), and
`web_search_result_location` (url, cited_text; verified only when the page text is supplied).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_QUOTES = {"‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "´": "'",
           "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"', "«": '"',
           "»": '"'}
_DASHES = {"‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-",
           "−": "-"}
_INVISIBLE = {"­": "", "​": "", "‌": "", "‍": "", "﻿": ""}


def normalise(text: str) -> str:
    """NFKC (ligatures, full-width), one quote mark for all quote styles, plain dashes, PDF line-break hyphenation
    removed, whitespace collapsed."""
    if not text:
        return ""
    t = unicodedata.normalize("NFKC", text)
    for table in (_QUOTES, _DASHES, _INVISIBLE):
        for a, b in table.items():
            t = t.replace(a, b)
    t = t.replace("'", '"')  # single vs double quotes are treated as the same mark
    t = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", t)  # "manage-\nment" -> "management"
    t = re.sub(r"\s+", " ", t)
    return t.strip()


@dataclass
class Source:
    """A document the agent was given. Use `text` for plain text, `pages` (1-based) for PDFs,
    `blocks` for custom content documents."""
    id: str
    title: str = ""
    text: str | None = None
    pages: dict[int, str] | None = None
    blocks: list[str] | None = None
    url: str | None = None


@dataclass
class Citation:
    type: str  # char_location | page_location | content_block_location | web_search_result_location
    cited_text: str
    source_id: str | None = None  # document index / id, or url for web results
    start: int | None = None
    end: int | None = None
    url: str | None = None

    @classmethod
    def from_api(cls, c: dict, document_ids: list[str] | None = None) -> "Citation":
        """Build from an API citation object (dict)."""
        t = c.get("type", "")
        doc = c.get("document_index")
        sid = document_ids[doc] if document_ids is not None and doc is not None and doc < len(document_ids) else (
            str(doc) if doc is not None else c.get("url"))
        if t == "char_location":
            return cls(t, c.get("cited_text", ""), sid, c.get("start_char_index"), c.get("end_char_index"))
        if t == "page_location":
            return cls(t, c.get("cited_text", ""), sid, c.get("start_page_number"), c.get("end_page_number"))
        if t == "content_block_location":
            return cls(t, c.get("cited_text", ""), sid, c.get("start_block_index"), c.get("end_block_index"))
        return cls(t, c.get("cited_text", ""), c.get("url"), url=c.get("url"))


@dataclass
class CitationCheck:
    ok: bool
    status: str  # verified | not_found | unknown_source | bad_location | empty | unverifiable
    detail: str = ""
    citation: Citation | None = field(default=None, repr=False)


def _scope_text(src: Source, c: Citation) -> tuple[str | None, str]:
    if c.type == "page_location":
        if not src.pages:
            return None, "source has no page text"
        start = c.start or 1
        end = c.end if c.end is not None and c.end > start else start + 1
        missing = [p for p in range(start, end) if p not in src.pages]
        if missing:
            return None, f"cited page(s) {missing} not in source"
        return "\n".join(src.pages[p] for p in range(start, end)), f"pages {start}–{end - 1}"
    if c.type == "content_block_location":
        if not src.blocks:
            return None, "source has no content blocks"
        start = c.start or 0
        end = c.end if c.end is not None and c.end > start else start + 1
        if end > len(src.blocks):
            return None, "cited block out of range"
        return "\n".join(src.blocks[start:end]), f"blocks {start}–{end - 1}"
    text = src.text if src.text is not None else (
        "\n".join(src.pages[p] for p in sorted(src.pages)) if src.pages else
        "\n".join(src.blocks) if src.blocks else None)
    return text, "whole document"


def verify(c: Citation, sources: dict[str, Source]) -> CitationCheck:
    if not c.cited_text or not normalise(c.cited_text):
        return CitationCheck(False, "empty", "citation has no cited text", c)
    src = sources.get(c.source_id or "") or (sources.get(c.url) if c.url else None)
    if src is None:
        if c.type == "web_search_result_location":
            return CitationCheck(False, "unverifiable", "web result text not available to verify", c)
        return CitationCheck(False, "unknown_source", f"no source '{c.source_id}'", c)
    scope, where = _scope_text(src, c)
    if scope is None:
        return CitationCheck(False, "bad_location", where, c)
    if normalise(c.cited_text) in normalise(scope):
        return CitationCheck(True, "verified", f"found in {where}", c)
    return CitationCheck(False, "not_found", f"cited passage not found verbatim in {where}", c)
