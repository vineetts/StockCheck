# Stock Analyser

A local decision-support tool for long-term stock investing. Give it a ticker and it
places the company in its lifecycle phase, scores business quality, values it with the
methods that suit that phase, and returns a Buy / Watch / Pass decision with every figure
and claim referenced. A portfolio mode analyses your holdings, suggests target
allocations, proposes new candidates and flags Australian tax effects.

It does not trade, does not give personal financial advice and does not predict prices.
**It is a decision aid, not financial or tax advice.**

## Status

Specification agreed; build not yet started. The app described below is planned work,
built in the four phases of [`SPEC.md` §15](SPEC.md#15-delivery-plan):

| Phase | Scope | Status |
|---|---|---|
| 1 | Core single-stock engine (numbers only), Analyse page | Not started |
| 2 | Persistence, re-runs, review alerts, scheduler | Not started |
| 3 | AI agents and QA gates | Not started |
| 4 | Portfolio, candidate discovery, AU tax flags | Not started |

A working prototype lives in [`valuation_tool/`](valuation_tool/valuation_tool/README.md).
Its tested logic (statement mappings, currency handling, DCF maths, phase rules) will be
reused inside the new architecture; its single-file UI and JSON storage will not.

## Principles

- **Local-first.** App, SQLite database and scheduler run on your machine. Network calls
  go only to market data sources, the Anthropic API, and your SMTP server if email
  digests are on.
- **Code computes, AI reads.** All maths, scoring and checks are deterministic Python. AI
  only reads documents, searches and judges text.
- **Everything referenced, nothing invented.** Every figure has provenance, every AI claim
  has a citation verified by code, and missing data is shown as "not available".
- **You decide.** Every automatic value (phase, weights, scores, thresholds, assumptions)
  can be overridden.

## Markets

Australia (ASX) and the United States are required; India (NSE/BSE), Japan and the main
European exchanges are enabled for analysis. See [`SPEC.md` §4](SPEC.md#4-markets--configuration).

## Planned setup

Requires Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
cp .env.example .env             # then fill in your keys
```

`.env` holds `ANTHROPIC_API_KEY`, `SEC_USER_AGENT` (a contact email for SEC EDGAR) and
optional `SMTP_*` settings. Secrets live only in `.env` and are never logged, saved or
exported.

## Planned commands

These are created in Phase 1 and are not available yet.

| Command | Purpose |
|---|---|
| `streamlit run app/ui/main.py` | Run the app (opens at http://localhost:8501) |
| `python -m app.alerts.scheduler run [--digest]` | Scheduled review check, run by the OS scheduler |
| `pytest` | Offline test suite |
| `pytest -m live` | Opt-in live data contract tests |

## Repository layout

| Path | Contents |
|---|---|
| [`SPEC.md`](SPEC.md) | Product and technical specification; the source of truth |
| [`CLAUDE.md`](CLAUDE.md) | Working rules for building this repository |
| `DECISIONS.md` | Agreed deviations from the spec (created when the first one is made) |
| [`valuation_tool/`](valuation_tool/) | Prototype to reuse logic from |
| `app/`, `tests/` | Application and tests, per [`SPEC.md` §3.2](SPEC.md#32-directory-layout) (to come) |

## Data sources

yfinance (prices, statements, analyst data, news), SEC EDGAR (US cross-check and
filings), filings.xbrl.org and ASX announcements (best effort), user-uploaded report
PDFs, and the Anthropic web search tool for news and context. yfinance is an unofficial
API intended for personal use.

## Attribution

The lifecycle-phase framework, the 7-step analysis order and the phase-to-valuation-method
matrix are adapted from Brian Feroldi's Stock Simplifier (stocksimplifier.com, "The 5
Phases of a Company Lifecycle"). Thresholds, scoring, automation and all other methods are
this tool's own.
