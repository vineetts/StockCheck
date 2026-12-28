# Stock Analyser

A local decision-support tool for long-term stock investing. Give it a ticker and it
places the company in its lifecycle phase, scores business quality, values it with the
methods that suit that phase, and returns a Buy / Watch / Pass decision with every figure
and claim referenced. A portfolio mode analyses your holdings, suggests target
allocations, proposes new candidates and flags Australian tax effects.

It does not trade, does not give personal financial advice and does not predict prices.
**It is a decision aid, not financial or tax advice.**

## Status

Built in the four phases of [`SPEC.md` §15](SPEC.md#15-delivery-plan):

| Phase | Scope | Status |
|---|---|---|
| 1 | Core single-stock engine (numbers only), Analyse page | Built and run on live data. All tests pass, and phase detection agrees with 87% of [real benchmark companies](tests/benchmark/README.md) (target 80%). **Not accepted yet:** waiting for V to use it and confirm |
| 2 | Saving, re-runs, review alerts, scheduler | Not started |
| 3 | AI agents and QA gates | Not started |
| 4 | Portfolio, candidate discovery, AU tax flags | Not started |

**Working now:** enter a ticker to get its phase, area scores, fair value from up to 15
methods, expected return, margin of safety and a Buy / Watch / Pass decision. Every figure
expands to its formula and source, and you can override any automatic value.

**Not working yet:** nothing is saved between sessions (Phase 2). News, annual reports, AI
ratings, red flags, the hype check and automatic weight adjustments are missing, and the app
labels them "not run" (Phase 3). Total addressable market, replacement cost and sum of parts
need your own inputs until then.

Open questions and choices made where the spec is silent are in [`DECISIONS.md`](DECISIONS.md).

## Principles

- **Local-first.** App, SQLite database and scheduler run on your machine. Network calls
  go only to market data sources, the Anthropic API, and your SMTP server if email
  digests are on.
- **Code computes, AI reads.** All maths, scoring and checks are deterministic Python. AI
  only reads documents, searches and judges text.
- **Everything referenced, nothing invented.** Every figure has provenance, every AI claim (Phase 3)
  has a citation verified by code, and missing data is shown as "not available".
- **You decide.** Every automatic value (phase, weights, scores, thresholds, assumptions)
  can be overridden.

## Markets

Australia (ASX) and the United States are required; India (NSE/BSE), Japan and the main
European exchanges are enabled for analysis. See [`SPEC.md` §4](SPEC.md#4-markets--configuration).

## Setup

Requires Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install --require-hashes -r requirements-dev.lock
cp .env.example .env             # then set SEC_USER_AGENT
streamlit run app/ui/main.py     # from this folder; opens at http://localhost:8501
```

`SEC_USER_AGENT` is a name and contact email that SEC EDGAR asks for. Without it the
cross-check of US figures is skipped and the app says so. The other keys in `.env` belong to
later phases. Secrets live only in `.env` and are never logged, saved or exported.

The app has no login, so it accepts connections from this computer only. Streamlit reads that
setting from this folder, so start it here; the app shows a red warning if it is exposed.

The lock files pin every package with its checksum. To update them, run both commands, then the
tests, and commit the result:

```bash
uv pip compile --universal --python-version 3.11 --generate-hashes --upgrade -o requirements.lock pyproject.toml
uv pip compile --universal --python-version 3.11 --generate-hashes --upgrade --extra dev -o requirements-dev.lock pyproject.toml
```

**Before relying on a result:**

- Check the risk-free rate against the current 10-year government bond yield. The defaults
  are approximate.
- Add peer tickers. Without them the fair multiples are generic.

To change a threshold or weight for good, copy the keys you want from
[`app/defaults.toml`](app/defaults.toml) into a `config.toml` next to this file.
Fetched data is cached in `data/stockcheck.db`.

## Commands

| Command | Purpose | Status |
|---|---|---|
| `streamlit run app/ui/main.py` | Run the app | Working |
| `pytest` | Offline test suite | Working |
| `pytest -m live -s` | Checks against Yahoo and EDGAR, including the 15-second limit | Working. The EDGAR part needs `SEC_USER_AGENT` |
| `python -m tests.benchmark.record` | Fetch the benchmark companies; `pytest` then checks phase agreement | Working |
| `python -m app.alerts.scheduler run [--digest]` | Scheduled review check | Planned, Phase 2 |

## Repository layout

| Path | Contents |
|---|---|
| [`SPEC.md`](SPEC.md) | Product and technical specification; the source of truth |
| [`CLAUDE.md`](CLAUDE.md) | Working rules for building this repository |
| [`DECISIONS.md`](DECISIONS.md) | Deviations from the spec and open questions |
| [`valuation_tool/`](valuation_tool/) | Prototype to reuse logic from |
| `app/core/` | Calculations: metrics, phase, valuation methods, scoring, decision |
| `app/data/` | Yahoo and EDGAR sources, cache, reconciliation, provenance |
| `app/qa/` | Data gate, citation verifier, checks for agent output |
| `app/ui/`, `app/store/` | Streamlit pages; SQLite and background jobs |
| `requirements*.lock` | Exact package versions with checksums |
| `tests/` | Unit, golden, end-to-end, benchmark and live tests |

## Data sources

In use: yfinance (prices, statements, analyst estimates) and SEC EDGAR (US cross-check).
Planned for later phases: news, EDGAR filings, filings.xbrl.org and ASX announcements (best effort), user-uploaded report
PDFs, and the Anthropic web search tool for news and context. yfinance is an unofficial
API intended for personal use.

## Attribution

The lifecycle-phase framework, the 7-step analysis order and the phase-to-valuation-method
matrix are adapted from Brian Feroldi's Stock Simplifier (stocksimplifier.com, "The 5
Phases of a Company Lifecycle"). Thresholds, scoring, automation and all other methods are
this tool's own.
