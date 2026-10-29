"""QA gates (SPEC §11). Phase 1: Gate 1 (data gate) and Gate 2's deterministic code checks.

Outcomes, in increasing severity: pass < warning < fix < remove < block.
Data-integrity failures block; judgement failures (AI gatekeeper, Phase 3) give Low confidence.
"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.data.company import CompanyData
from app.data.reconcile import ReconReport
from app.qa import checks as QC
from app.qa.citations import Citation, Source, verify

ORDER = ["pass", "warning", "fix", "remove", "block"]


def worst(outcomes: list[str]) -> str:
    return max(outcomes, key=ORDER.index) if outcomes else "pass"


@dataclass
class Issue:
    code: str
    outcome: str  # warning | fix | remove | block
    message: str
    kind: str = "integrity"  # integrity | judgement
    subject: str = ""


@dataclass
class GateResult:
    gate: str
    issues: list[Issue] = field(default_factory=list)
    passed: list[str] = field(default_factory=list)

    @property
    def outcome(self) -> str:
        return worst([i.outcome for i in self.issues])

    @property
    def blocked(self) -> bool:
        return self.outcome == "block"

    @property
    def block_reasons(self) -> list[str]:
        return [i.message for i in self.issues if i.outcome == "block"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.outcome == "warning"]


# ---------------------------------------------------------------------- Gate 1: data gate
def gate1(co: CompanyData, recon: ReconReport | None, now: dt.datetime | None = None) -> GateResult:
    """Critical: price, shares outstanding, ≥ 1 year of income statement. Freshness within TTL.
    Two-source reconciliation (§5.4)."""
    g = GateResult("Gate 1: data")
    if co.price.ok and co.price.value > 0:
        g.passed.append(f"price available ({co.price.value:,.2f} {co.currency})")
    else:
        g.issues.append(Issue("missing_price", "block", "No price: the ticker may be wrong or delisted."))
    if co.shares.ok and co.shares.value > 0:
        g.passed.append("shares outstanding available")
    else:
        g.issues.append(Issue("missing_shares", "block", "Shares outstanding not available."))
    if not co.fx.ok:
        g.issues.append(Issue("missing_fx", "block",
                              f"No {co.fin_currency}/{co.currency} exchange rate, so reported figures cannot be "
                              "converted."))
    if co.income_years >= 1:
        g.passed.append(f"{co.income_years} years of income statement")
    else:
        g.issues.append(Issue("missing_income", "block", "No income statement data (need at least one year)."))

    now = now or dt.datetime.now(dt.timezone.utc)
    for s in co.sources:
        if not s.ok:
            g.issues.append(Issue("source_failed", "warning", f"{s.name} could not be fetched: {s.error}",
                                  subject=s.name))
            continue
        age = None
        if s.fetched_at:
            age = (now - dt.datetime.fromisoformat(s.fetched_at)).total_seconds()
        if s.stale or (age is not None and s.ttl_s is not None and age > s.ttl_s):
            extra = f" (refresh failed: {s.error})" if s.error else ""
            g.issues.append(Issue("stale", "warning", f"{s.name} is older than its cache lifetime "
                                  f"(fetched {s.fetched_at}){extra}.", subject=s.name))
        else:
            g.passed.append(f"{s.name} fresh")

    if recon is None:
        pass
    elif recon.status == "done":
        g.passed.append(f"reconciliation: {len(recon.compared)} values compared with SEC EDGAR")
        for i in recon.mismatches:
            g.issues.append(Issue("reconcile_mismatch", "warning",
                                  f"{i.concept} {i.period}: Yahoo {i.yahoo:,.0f} vs EDGAR {i.edgar:,.0f} "
                                  f"({i.diff:.1%} > {recon.tolerance:.0%}); EDGAR figure used.",
                                  subject=f"{i.concept}:{i.period}"))
    elif not recon.warn:
        g.passed.append(f"two-source reconciliation not applicable: {recon.reason}")
    else:
        g.issues.append(Issue("reconcile_not_run", "warning", f"Two-source reconciliation {recon.status}: "
                              f"{recon.reason}", subject="reconciliation"))
    return g


# ---------------------------------------------------------------------- Gate 2: agent output (code checks)
class CitationModel(BaseModel):
    type: str
    cited_text: str
    source_id: str | None = None
    start: int | None = None
    end: int | None = None
    url: str | None = None


class WeightAdjustmentModel(BaseModel):
    area: str
    delta: float
    reason: str = ""


class ClaimModel(BaseModel):
    id: str
    text: str = Field(min_length=1)
    citations: list[CitationModel] = Field(default_factory=list)
    score: float | None = None
    weight_adjustment: WeightAdjustmentModel | None = None
    date: dt.date | None = None
    affects_score: bool = False


class AgentOutput(BaseModel):
    """Common envelope for agent outputs; Phase 3 agent schemas extend it."""
    agent: str
    claims: list[ClaimModel] = Field(default_factory=list)


@dataclass
class ClaimVerdict:
    claim_id: str
    outcome: str
    issues: list[Issue] = field(default_factory=list)


@dataclass
class Gate2Result(GateResult):
    output: BaseModel | None = None
    verdicts: dict[str, ClaimVerdict] = field(default_factory=dict)

    @property
    def kept_claims(self) -> list:
        if self.output is None:
            return []
        return [c for c in getattr(self.output, "claims", [])
                if self.verdicts.get(c.id) is None or self.verdicts[c.id].outcome in ("pass", "warning")]

    @property
    def needs_retry(self) -> bool:
        return self.outcome == "fix"

    def feedback(self) -> str:
        """Specific feedback returned to the agent on a Fix outcome (§11.6)."""
        return "\n".join(f"- [{i.subject or 'output'}] {i.message}" for i in self.issues if i.outcome == "fix")


def gate2_code_checks(raw: Any, sources: dict[str, Source], known: list[QC.KnownNumber], cfg: dict,
                      schema: type[BaseModel] = AgentOutput, attempt: int = 0,
                      window: tuple[dt.date, dt.date] | None = None) -> Gate2Result:
    """Deterministic checks on one agent output. On failures the outcome is Fix while retries
    remain (attempt < max_fix_retries), then Remove (claim dropped / unverified), or Block when a
    corrupted citation backs a score."""
    qc = cfg["qa"]
    can_retry = attempt < qc["max_fix_retries"]
    res = Gate2Result("Gate 2: agent output (code checks)")
    try:
        data = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        out = schema.model_validate(data)
    except (ValidationError, json.JSONDecodeError, TypeError) as e:
        res.issues.append(Issue("schema_invalid", "fix" if can_retry else "remove",
                                f"Output does not match the schema: {str(e)[:500]}"))
        return res
    res.output = out
    res.passed.append("schema valid")

    for claim in getattr(out, "claims", []):
        v = ClaimVerdict(claim.id, "pass")

        def flag(code, msg, final=None):
            outcome = "fix" if can_retry else (final or "remove")
            v.issues.append(Issue(code, outcome, msg, subject=claim.id))

        if claim.score is not None and not (qc["score_min"] <= claim.score <= qc["score_max"]):
            flag("score_range", f"score {claim.score} outside {qc['score_min']}–{qc['score_max']}")
        if claim.weight_adjustment is not None and abs(claim.weight_adjustment.delta) > qc["weight_adjust_max"]:
            flag("weight_range", f"weight adjustment {claim.weight_adjustment.delta:+} exceeds ±{qc['weight_adjust_max']}")
        verified_text = []
        if not claim.citations:
            flag("no_citation", "claim has no citation")
        for cm in claim.citations:
            check = verify(Citation(cm.type, cm.cited_text, cm.source_id, cm.start, cm.end, cm.url), sources)
            if check.ok:
                verified_text.append(cm.cited_text)
            elif check.status == "unverifiable":
                v.issues.append(Issue("citation_unverifiable", "warning",
                                      f"citation could not be checked: {check.detail}", subject=claim.id))
            else:
                flag("citation_not_found", f"citation failed ({check.status}): {check.detail}",
                     final="block" if claim.affects_score else "remove")
        bad = QC.unmatched_numbers(claim.text, known, qc["number_rel_tolerance"], qc["number_pct_tolerance"],
                                   " ".join(verified_text) if qc["allow_numbers_in_cited_passage"] else "")
        for b in bad:
            flag("number_mismatch", f"number '{b.text}' does not match the data layer"
                                    f"{' or its cited passage' if qc['allow_numbers_in_cited_passage'] else ''}")
        if window is not None and claim.date is not None and not (window[0] <= claim.date <= window[1]):
            flag("date_window", f"date {claim.date} outside {window[0]}–{window[1]}")
        v.outcome = worst([i.outcome for i in v.issues])
        res.verdicts[claim.id] = v
        res.issues.extend(v.issues)
        if v.outcome == "pass":
            res.passed.append(f"claim {claim.id} passed")
    return res
