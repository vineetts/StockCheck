# Stock Analyser

A local decision-support tool for long-term stock investing (see `SPEC.md`). It places a company in
its lifecycle phase, judges quality and value by that phase's standards, and ends with Buy, Watch or
Pass, with every figure referenced. Decision aid, not financial or tax advice.

The lifecycle-phase framework, the 7-step order and the phase-to-valuation-method matrix are adapted
from Brian Feroldi's Stock Simplifier (stocksimplifier.com, "The 5 Phases of a Company Lifecycle").
Thresholds, scoring and all other methods are this tool's own.

## Status

| Phase | Scope | Status |
|---|---|---|
| 1 | Core single-stock engine, numbers-only | Built; offline tests pass. Live tests to be run locally (see below) |
| 2 | Persistence, re-runs, alerts | Not started |
| 3 | Agents and QA | Not started |
| 4 | Portfolio, discovery, tax | Not started |
| §19 | Trade history, performance, what-ifs (added; built early at the user's request) | Built; offline tests pass |

## Setup

Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install --require-hashes -r requirements-dev.lock   # exact, hash-checked versions
pip install --no-deps -e .
cp .env.example .env               # then set SEC_USER_AGENT="Your Name you@example.com"
```

`SEC_USER_AGENT` turns on the US two-source check against SEC EDGAR. Without it, US analyses run
and say that the cross-check was skipped. Secrets stay in `.env`; they are never logged or saved.

## Run

```bash
python -m app
```

(or `streamlit run app/ui/main.py` from the project folder). Pick a market, type a ticker (`BHP`, `AAPL`, `BRK.B`), a full Yahoo symbol (`SHEL.L`, `7203.T`) or a
company name, optionally add peer tickers, then press **Analyse**. Fetching runs in the background;
the page shows progress. Every automatic value (phase, assumptions, fair multiples, method weights,
area weights, area scores, the Buy threshold) can be overridden in the sidebar or on its tab.

The database lives in `var/stock_analyser.db` (override with `STOCK_ANALYSER_DB`).

The app listens on `localhost` only (`python -m app`, or `.streamlit/config.toml` when started from the project folder; the page shows a red warning if it is ever reachable from the network). It has no login, so do not change
`server.address` to expose it on a network: anyone who can reach it could see and change your
portfolio. To use it from another device, tunnel instead, e.g. `ssh -L 8501:localhost:8501 you@your-machine`.

## Portfolio performance (SPEC §19)

Open **Portfolio performance** in the sidebar.

- **Trades & upload:** download the CSV template, or upload any broker's CSV and check the column
  mapping it detects. Rows it can't read are listed with their line numbers. Import adds to (or
  replaces) your trades; you can also add or delete trades by hand.
- **Performance:** pick a preset, an Australian financial year, or custom dates. You get capital
  gain, dividends, currency gain, total return and an annualised money-weighted return, a value
  vs invested chart, and breakdowns by holding, market, region, sector, currency or type.
- **What if:** "what if I had bought X on date Y with $Z?", using real prices, dividends and FX up to
  today or a sell date. Add a future date for bear/base/bull scenarios (assumptions, not forecasts).
  What-ifs can be included in the portfolio view.

## Tests

```bash
pytest                      # offline suite: unit, golden, fixtures, QA seeded errors, end-to-end
pytest -m live -s           # opt-in: live Yahoo/EDGAR contract tests, phase benchmark, 15-second timing
```

The phase benchmark writes `tests/contract/phase_benchmark_results.csv` and prints every miss.
Phase 1 is accepted when the benchmark agrees on at least 80% and a live numbers-only run takes
under 15 seconds.

## What Phase 1 does

- **Data layer** (`app/data`): yfinance adapter behind a `MarketDataSource` interface; market registry
  (AU, US, India, Japan, 11 European exchanges); ticker and name resolution; FX conversion and minor
  units (GBp, ZAc, ILA); SQLite cache with the §5.3 lifetimes (stale data is used, and flagged, when a
  refresh fails); SEC EDGAR reconciliation for US stocks (EDGAR wins on mismatch). Every figure
  carries provenance: source, field, period, as-of date, fetch time, URL and FX.
- **Core engine** (`app/core`): metrics, phase detection with confidence, the full valuation method
  catalogue (TAM, replacement cost and sum of parts show "needs agent"), weights matrix, sector rules
  (banks, insurers, REITs, miners), quality checks, Dividend Safety, numbers-based area ratings,
  business score, margin-of-safety rules, valuation call, expected return, decision and the
  "fragile" flag.
- **QA** (`app/qa`): Gate 1 (data gate) and Gate 2 code checks (schema, ranges, citations verified
  verbatim against their source pages, numbers matched to the data layer, date windows), ready for
  the Phase 3 agents.
- **UI** (`app/ui`): the Analyse page with the nine tabs of §6.14 and a QA & sources tab listing the
  provenance of every figure.

## Things to know

- **Check the risk-free rates.** Registry defaults are approximate. Override per analysis in the sidebar
  with the current 10-year government bond yield.
- **Add peers.** Without peers, fair multiples fall back to generic defaults, with a warning.
- **History is short.** Yahoo gives about four annual statements, so trends are 3–4-year trends.
- **yfinance is unofficial** (personal use). If every ticker fails, run `pip install -U yfinance`.
- Interpretations of the spec are recorded in `DECISIONS.md`.

## Layout

```
app/
  config.py        every threshold and weight (SPEC numbers are configurable defaults)
  pipeline.py      fetch (background job) and analyse (pure, fast)
  jobs.py          background job runner writing progress to SQLite
  services.py      wiring for the UI
  data/            registry, yahoo, edgar, fx, reconcile, provenance, cache, resolve
  core/            metrics, phase, wacc, methods/, weights, scoring, hype, expected_return, decision
  qa/              citations, checks, gates
  store/           SQLite and migrations
  ui/              Streamlit pages
tests/  unit/ golden/ fixtures/ e2e/ contract/ (live) eval/ (Phase 3)
valuation_tool/    the original prototype, kept for reference
```
