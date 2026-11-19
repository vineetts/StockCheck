# Stock Analyser: Product & Technical Specification

Version 1.0 · Status: agreed for build · Owner: V

This document is the single source of truth for building the Stock Analyser. It records
every functional decision agreed during design, the architecture, the quality and testing
requirements, and the phased delivery plan. Where this spec gives a number (threshold,
weight, limit), treat it as a **configurable default**, not a hard-coded constant.

---

## 1. Purpose

A **local** decision-support tool for long-term stock investing. It applies established
financial valuation and quality techniques, organised around a company's lifecycle phase,
and produces referenced, explainable outputs that help the user decide. It does not trade,
does not give personal financial advice, and does not predict prices.

### 1.1 Primary functions

1. **Analyse a stock.** The user gives a ticker. The tool returns lifecycle phase, area
   scores, business score, fair value (phase-weighted across methods), expected return,
   hype check, context (news, policy, analyst, market), and a Buy / Watch / Pass decision,
   with every figure and claim referenced.
2. **Analyse a portfolio.** The user gives their holdings. The tool analyses each holding
   and the portfolio as a whole, suggests target allocation proportions with reasons,
   proposes new candidates sourced from news and market signals, and flags Australian tax
   effects.

### 1.2 Supporting features

- Saved analyses (last save only), re-run comparison with review prompts.
- Review alerts: in-app Review page plus a scheduled background check with desktop
  notifications and an optional email digest.
- QA gatekeeping across all AI and data outputs.
- User overrides on every automatically derived value (phase, weights, area scores,
  decision thresholds, fair multiples, assumptions).

### 1.3 Design principles

1. **Local-first.** App, database and scheduler run on the user's machine. Network calls are
   limited to: market data sources (§5), the Anthropic API (§10), and the user's SMTP server
   if email digests are enabled.
2. **Code computes, AI reads.** All maths, scoring, checks and orchestration are
   deterministic Python. AI is used only for reading documents, searching and judging text.
3. **Everything referenced, nothing invented.** Every figure carries provenance; every AI
   claim carries a verified citation; missing data is shown as "not available" (§12).
4. **Explainable over precise.** Every score shows its components and reasons. Reasons are
   displayed more prominently than scores.
5. **The user decides.** Every automatic value can be overridden. Alerts mean "take a look",
   not "act".
6. **Phase first.** The company's lifecycle phase determines which metrics matter and which
   valuation methods apply.

### 1.4 Out of scope (v1)

Trade execution or broker integration; tax regimes other than Australia; full-exchange
scanning; retaining history beyond the last save; multi-user or hosted deployment;
technical/chart-based trading signals; options, bonds and crypto analysis.

### 1.5 Attribution

The lifecycle-phase framework, the 7-step analysis order, and the phase-to-valuation-method
matrix are adapted from Brian Feroldi's Stock Simplifier (stocksimplifier.com, "The 5 Phases
of a Company Lifecycle"). Thresholds, scoring, automation and all other methods are this
tool's own. The UI must credit the framework.

---

## 2. Glossary

| Term | Meaning |
|---|---|
| Phase | Lifecycle stage 1–5: Startup, Hyper Growth, Operating Leverage, Capital Return, Decline |
| Area | One of four business-quality areas: Moat, Management, Growth & profits, Balance sheet |
| Check | An automatic test returning pass / warn / fail / n.a. |
| Method | A valuation technique producing a fair value per share |
| Fair value | Weighted blend of method values |
| MoS | Margin of safety: required discount of price below fair value |
| Expected return (ER) | Annual return implied by buying at today's price, given the forecast |
| Gate | A QA checkpoint (§11) |
| Provenance | Source, field, as-of date, fetch time and URL attached to a figure |
| Snapshot | The key values stored at the last Save, used for re-run comparison and alerts |

---

## 3. Architecture

### 3.1 Stack

- Python 3.11+
- Streamlit (UI), multipage
- SQLite (storage; single file, WAL mode)
- yfinance (primary market data), httpx (other HTTP sources)
- Anthropic Python SDK (agents)
- pandas, numpy, altair
- plyer (cross-platform desktop notifications), smtplib (email)
- pytest, pytest-asyncio, respx or equivalent for HTTP mocking

No agent framework. Orchestration is plain Python with asyncio for parallelism.

### 3.2 Directory layout

```
stock-analyser/
  CLAUDE.md                 working rules for Claude Code
  SPEC.md                   this document
  pyproject.toml
  .env.example              ANTHROPIC_API_KEY, SEC_USER_AGENT, SMTP_* (never committed)
  app/
    ui/                     Streamlit pages: review, analyse, portfolio, settings, run_log
    core/                   metrics, phase, methods/, scoring, decision, expected_return,
                            hype, dividend_safety, allocation, tax_au
    data/                   registry (markets), yahoo, edgar, xbrl_eu, fx, documents,
                            reconcile, provenance, cache
    agents/                 llm client, brief, orchestrator, one module per agent
    qa/                     deterministic checks, citation verifier, gatekeeper, gates
    alerts/                 triggers, notify, scheduler (CLI entry point)
    store/                  db, schema, migrations
  tests/
    unit/ golden/ fixtures/ eval/ e2e/ contract/
```

### 3.3 Runtime components

1. **UI (Streamlit).** Renders pages; never performs long work in the request thread.
2. **Job runner.** Long runs (agent analysis, portfolio runs) execute as background jobs
   (thread or process pool) that write progress and results to SQLite. The UI polls.
3. **Data layer.** Fetch, normalise, cache, reconcile, attach provenance.
4. **Core engine.** Deterministic calculations (§6).
5. **Agent layer.** AI calls orchestrated by code (§10).
6. **QA layer.** Gates applied to data, agent outputs, decisions and re-run prompts (§11).
7. **Scheduler.** Separate CLI process run by the OS scheduler (§9).

### 3.4 Single-stock pipeline (dependency order)

```
resolve ticker ──> fetch data (parallel sources) ──> DATA GATE
   ──> metrics ──> phase (auto or override)
   ──> weights: phase defaults + automatic adjustments (set BEFORE scores) + overrides
   ──> [parallel] valuation methods | quality checks | agents (report, news, policy, TAM, hype)
   ──> AGENT OUTPUT GATE (per agent)
   ──> area scores ──> business score ──> fair value, ER, MoS rules ──> decision
   ──> DECISION GATE ──> synthesis (Opus, only for final narrative and conflicts) ──> display
```

Independent steps run concurrently. Only true dependencies wait.

---

## 4. Markets & configuration

### 4.1 Market registry

Markets are entries in a registry, each defining: Yahoo suffix, display name, currency,
default risk-free rate, equity risk premium, terminal growth, tax rate, reporting cadence,
annual-report source, and whether it is enabled for candidate discovery.

| Market | Suffix | Analysis | Discovery default | Report source |
|---|---|---|---|---|
| Australia (ASX) | .AX | Required | On | Best-effort fetch (§5.4), else upload |
| United States | none | Required | On | SEC EDGAR |
| India (NSE/BSE) | .NS/.BO | Enabled | Off | Upload |
| Japan (Tokyo) | .T | Enabled | Off | EDINET (extension), else upload |
| Europe (LSE, Xetra, Paris, Amsterdam, SIX, Milan, Madrid, Nordics, Brussels) | various | Enabled | Off | filings.xbrl.org (extension), else upload |

Adding a market must require only a registry entry plus, optionally, a report-source adapter.

### 4.2 Settings (stored in SQLite, editable in Settings page)

Risk-free rate and ERP per market (shown with a "check current 10-year yield" note);
enabled discovery markets; tax residency (AU only in v1); portfolio guardrails (§7.3);
alert thresholds (§9); model per agent and effort (§10); monthly AI budget cap; email
digest on/off and schedule.

---

## 5. Data layer

### 5.1 Sources

| Source | Use | Notes |
|---|---|---|
| yfinance | Prices, statements (≈4 annual, ≈4–5 quarterly), profile, analyst data, news, earnings dates | Unofficial. Isolate behind an interface so a paid provider can replace it |
| SEC EDGAR | US fundamentals cross-check (companyfacts), 10-K/10-Q/8-K filings, Form 4 insider trades | Requires a declared User-Agent with contact email; respect SEC fair-access rate limits |
| filings.xbrl.org | EU annual reports (extension) | Coverage varies |
| ASX announcements | AU annual/half-year reports, Appendix 3Y director trades | No stable official API; best-effort adapter, must fail gracefully to upload |
| User upload | Any report PDF | Always available |
| Anthropic web search tool | News, policy, politics, global context (via agents) | Results carry citations |

### 5.2 Normalisation

- Ticker resolution: accept local codes or full Yahoo symbols; US dots → dashes
  (BRK.B → BRK-B); name → ticker lookup via Yahoo search.
- Currency: convert reported financials to quote currency at live FX; convert minor units
  (GBp, GBX, ZAc, ILA) to major units. Record the FX rate and time in provenance.
- Statement rows: map multiple possible row labels per concept (prototype `data.py` has the
  working mappings). FCF = OCF + capex (capex negative) when FCF row missing.
- Dual listings: deduplicate by company; prefer the user's market.

### 5.3 Caching (SQLite `cache` table)

| Data | TTL |
|---|---|
| Price, FX | 15 minutes during market hours, else until next open |
| Statements, profile | 7 days, or until a newer period is detected |
| Analyst data, news | 6 hours |
| Documents (reports) | Permanent, keyed by content hash |
| Agent results on a document | Permanent per (document hash, agent, prompt version, model) |
| Agent results on news/search | 24 hours |

### 5.4 Reconciliation (two-source check)

For US stocks compare Yahoo against EDGAR companyfacts for revenue, net income, operating
cash flow, total debt, shares. Tolerance 2% (configurable). Mismatches are flagged in the
QA panel; the EDGAR figure wins for US filings. For other markets, compare against the
uploaded/fetched report figures when available.

### 5.5 Provenance

Every figure displayed or used in a calculation carries: source, field/row label, period,
as-of date, fetched-at timestamp, URL where available, and FX applied. The UI exposes
provenance on hover/expand.

### 5.6 Freshness

Each run fetches fresh price, FX, analyst, news and macro data. Statement-based values change
only when new statements exist. A staleness banner appears if any source used is older than
its TTL at run time.

---

## 6. Function 1: Analyse a stock

### 6.1 Inputs

Ticker (any registry market). Optional: annual/half-year report upload, peer tickers,
any override. If a saved analysis exists, its overrides, weights, thesis and risks load
automatically.

### 6.2 Metrics (core/metrics.py)

Computed from statements, all with provenance:
revenue CAGR (all available years) and latest YoY; gross, operating, FCF and net margins
(series, latest, trend in points/year, gross-margin standard deviation); operating income
CAGR; FCF CAGR; effective tax rate (clamped 0–40%, default 25%); ROIC = operating income ×
(1 − tax) ÷ invested capital (fallback equity + debt − cash); net debt; net debt/EBITDA;
interest cover; share-count CAGR; stock-based comp % revenue; cash conversion (FCF/net
income); capital-return ratio ((dividends + buybacks)/OCF); dividend cover (FCF/dividends);
current ratio; cash runway (cash ÷ annual cash burn); Rule of 40 (revenue growth % + FCF
margin %); owner earnings (net income + D&A − maintenance capex, maintenance capex
approximated as D&A unless overridden).

### 6.3 Phase detection (core/phase.py)

Three signals (displayed with values):
1. Revenue growing: 3–5 year CAGR > 3%.
2. Profitable: operating margin > 0, with direction.
3. Returning capital: capital-return ratio ≥ 25%.

Rules (g = revenue CAGR, om = latest operating margin, crr = capital-return ratio):

| Condition (evaluated in order) | Phase |
|---|---|
| g < −2% | 5 Decline |
| om < 0 and g ≥ 10% and om ≥ −40% | 2 Hyper Growth |
| om < 0 otherwise | 1 Startup |
| crr ≥ 40% | 4 Capital Return |
| g ≥ 10% or operating-margin trend > +1 pt/yr | 3 Operating Leverage |
| otherwise | 4 Capital Return |

Confidence is **low** when |g − 10%| < 2 pts, |om| < 2 pts, or |crr − 40%| < 8 pts; the UI
prompts the user to confirm. Insufficient history (< 2 years) → phase unknown, analysis
limited, decision never Buy. User can override the phase; overrides persist on Save.
Financials (banks, insurers) and REITs get a sector banner; see §6.5.4.

### 6.4 Valuation methods (core/methods/)

Each method returns value per share (or n.a. with reason) plus inputs and provenance.

| Method | Formula / approach | Source of fair multiple / inputs |
|---|---|---|
| Total addressable market (TAM) | TAM × achievable share × mature net margin × mature P/E, discounted back N years at WACC, ÷ shares | TAM agent (cited) + defaults; user override |
| Price to sales (P/S) | revenue/share × fair P/S | Peer median |
| Price to gross profit (P/GP) | gross profit/share × fair P/GP | Peer median (peer P/S ÷ peer gross margin) |
| Forward P/E | forward EPS × fair forward P/E | Consensus forward EPS (Yahoo); fallback EPS × (1+g), labelled |
| Forward P/FCF | forward FCF/share × fair P/FCF | Fallback FCF × (1+g), labelled |
| Trailing P/E | EPS × fair P/E | Peer median |
| Trailing P/FCF | FCF/share × fair P/FCF | Peer median |
| DCF | Two-stage FCF DCF at WACC, growth fading linearly to terminal; minus net debt | Prototype `valuation.py` |
| Reverse DCF | Growth that equates DCF to price (bisection, −50% to +100%) | Used as a check and in the hype check |
| EV/EBITDA | (EBITDA × fair multiple − net debt) ÷ shares | Peer median |
| P/Owner earnings | owner earnings/share × fair multiple | Peer P/FCF median as proxy |
| Graham number | √(22.5 × EPS × BVPS) | n.a. if either ≤ 0 |
| Book value | BVPS × fair P/B | Peer median |
| Replacement cost | Agent estimate of asset replacement value, cited | TAM agent; user override |
| Sum of parts | Segment values summed (segment data from report) | Report agent; user override |

**Fair multiples.** Default to peer medians, excluding negatives and outliers (caps: P/E
150, P/B 50, EV/EBITDA 80, P/S 60, P/GP 120). Peers come from the user, or are proposed by the
peer agent (§10) and must resolve to valid tickers. Without peers: generic defaults (P/E 15,
EV/EBITDA 10, P/S 3, P/GP 6, P/B 2) with a warning, strongest for phases 1–2.

**WACC.** Cost of equity = rf + β × ERP (β from Yahoo, default 1.0); cost of debt default
rf + 2%; weights at market value of equity and book debt. User override available.

### 6.5 Phase-to-method weights

#### 6.5.1 Rating scale

Best fit = 3, Useful = 2, Somewhat useful = 1, Not useful = 0. Normalise ratings to weights
summing to 100% over methods that produced a value.

#### 6.5.2 Matrix

Rows marked † are Feroldi's published ratings; others are this tool's additions.

| Method | 1 Startup | 2 Hyper | 3 Op. leverage | 4 Cap. return | 5 Decline |
|---|---|---|---|---|---|
| TAM † | 2→capped 1 | 2→capped 1 | 1 | 0 | 0 |
| P/S † | 2 | 2 | 2 | 1 | 0 |
| P/GP † | 1 | 2 | 2 | 1 | 0 |
| Forward P/E † | 0 | 0 | 2 | 2 | 0 |
| Forward P/FCF † | 0 | 0 | 2 | 2 | 0 |
| Trailing P/E † | 0 | 0 | 1 | 2 | 0 |
| Trailing P/FCF † | 0 | 0 | 1 | 2 | 0 |
| DCF † | 0 | 0 | 1 | 3 | 0 |
| Reverse DCF † | check only | check only | check only | check only | check only |
| EV/EBITDA | 0 | 0 | 1 | 2 | 0 |
| P/Owner earnings | 0 | 0 | 0 | 2 | 0 |
| Graham number | 0 | 0 | 0 | 1 | 2 |
| Book value † | 0 | 0 | 0 | 0 | 2 |
| Replacement cost † | 0 | 0 | 0 | 0 | 1 (capped) |
| Sum of parts † | 0 | 0 | 0 | 0 | 1 (capped) |

Reverse DCF is never blended into fair value; it is shown as "growth the price assumes" and
feeds the hype check. Lower-confidence estimated methods (TAM, replacement cost, sum of
parts) are capped at rating 1 in every phase.

#### 6.5.3 Overrides

User may switch to custom method weights; custom weights persist on Save.

#### 6.5.4 Sector rules

- Banks and insurers: replace FCF methods with P/B and return-on-equity based value
  (fair P/B = ROE ÷ cost of equity, Gordon-style); balance-sheet checks use capital ratios
  where available, else banner "limited applicability".
- REITs: P/B (NAV proxy), dividend cover and payout from FFO when available.
- Miners and commodity producers: use mid-cycle earnings (average of available years)
  instead of latest for earnings and FCF methods; flag cyclical.

### 6.6 Expected return (core/expected_return.py)

ER is the discount rate r that makes the DCF (same forecast, terminal growth, net debt)
equal to today's price; solve by bisection with r > terminal growth. Display ER alongside
WACC: ER − WACC is the excess return used in portfolio ranking. For phases where DCF is not
weighted, ER is still shown if FCF > 0 (labelled "indicative"); if FCF ≤ 0, ER is derived
from hype-check scenario values (probability-weighted value grown to year 5) and labelled
"scenario-based", else n.a.

### 6.7 Quality checks (core/scoring.py)

Status scoring: pass 1, warn 0.5, fail 0, n.a. excluded. Thresholds (good / ok):

| Area | Check | Phases | Pass / warn thresholds |
|---|---|---|---|
| Moat | Gross-margin trend | all | ≥ −0.5 pt/yr / ≥ −2 pt/yr |
| Management | Share-count CAGR | 1–2 | ≤ 3% / ≤ 6% |
| Management | Share-count CAGR | 3, 5 | ≤ 0.5% / ≤ 2% |
| Management | Share-count CAGR | 4 | ≤ 0% / ≤ 1% |
| Management | SBC % revenue | 1–2 | ≤ 10% / ≤ 20% |
| Management | SBC % revenue | 3–5 | ≤ 5% / ≤ 10% |
| Management | ROIC vs WACC | 3–5 | ≥ WACC + 3 pts / ≥ WACC |
| Management | Cash returned, not defending | 5 | crr ≥ 30% / ≥ 10% |
| Growth & profits | Revenue growth | 1 | ≥ 30% / ≥ 15% |
| Growth & profits | Revenue growth | 2 | ≥ 20% / ≥ 10% |
| Growth & profits | Losses narrowing (op-margin trend) | 2 | ≥ +1 pt/yr / ≥ 0 |
| Growth & profits | Rule of 40 (software industries) | 2–3 | ≥ 40 / ≥ 25 |
| Growth & profits | Operating profit outgrowing revenue | 3 | op-income CAGR > revenue CAGR / op-income CAGR > 0 |
| Growth & profits | Operating margin expanding | 3 | ≥ +0.5 pt/yr / ≥ −0.5 pt/yr |
| Growth & profits | FCF growing | 3 | FCF CAGR > 0 / latest FCF > 0 |
| Growth & profits | Revenue still growing | 4 | ≥ 2% / ≥ 0% |
| Growth & profits | Dividend covered by FCF | 4 (if dividend) | ≥ 1.5× / ≥ 1.0× |
| Growth & profits | Profits backed by cash | net income > 0 | FCF/NI ≥ 0.9 / ≥ 0.6 |
| Balance sheet | Cash runway | 1–2 (if burning) | ≥ 3 yrs / ≥ 1.5 yrs |
| Balance sheet | Debt load | all | net cash or ND/EBITDA ≤ 2× / ≤ 3.5× (net debt with EBITDA ≤ 0 = fail) |
| Balance sheet | Interest cover | if interest | ≥ 8× / ≥ 3× |
| Balance sheet | Current ratio | 5 | ≥ 1.5 / ≥ 1.0 |

**Dividend Safety score (0–5)** for dividend payers, one point each: FCF payout ≤ 60%; FCF
covered the dividend in every available year; ND/EBITDA ≤ 2.5×; no annual net loss in
available years; no dividend cut in available years. Shown in Growth & profits; feeds the
dividend-cut alert.

**Red flags** (displayed in Risks; each also a failing check where applicable): auditor
change or qualified opinion, large goodwill impairment, customer concentration > 20% of
revenue, related-party transactions, frequent "adjusted" metrics. Detected by the report
agent, cited, QA-verified.

### 6.8 Area scores and business score

Each area produces a 0–5 score:

| Area | Composition |
|---|---|
| Moat | 50% numbers-based moat rating + 50% AI moat rating (if available; else 100% numbers) |
| Management | 50% numbers-based management rating + 50% AI management rating (same rule) |
| Growth & profits | Mean of applicable checks × 5 |
| Balance sheet | Mean of applicable checks × 5 |

**Numbers-based moat rating** (mean of available sub-scores, each 0–5): gross margin level
(≥ 60% → 5, 40–60% → 3.5, 20–40% → 2, < 20% → 1); gross-margin trend check (×5); ROIC −
WACC averaged over available years (≥ +10 pts → 5, +5 → 4, 0 → 2.5, < 0 → 1); gross margin
vs peer median (≥ +10 pts → 5, ±5 → 3, ≤ −10 → 1).

**Numbers-based management rating**: mean of the Management-area checks × 5, plus insider
ownership sub-score (≥ 10% → 5, 5–10% → 4, 1–5% → 3, < 1% → 2, unavailable → excluded).

**AI ratings** come from the report analyst (§10), each with cited reasons; QA-gated.

**Overrides.** The user can replace any area score; the UI shows suggested vs overridden.

**Business score** = Σ area score × area weight.

### 6.9 Area weights

#### 6.9.1 Phase defaults

| Phase | Moat | Management | Growth & profits | Balance sheet |
|---|---|---|---|---|
| 1 Startup | 20 | 15 | 40 | 25 |
| 2 Hyper Growth | 25 | 15 | 45 | 15 |
| 3 Operating Leverage | 25 | 20 | 35 | 20 |
| 4 Capital Return | 30 | 30 | 20 | 20 |
| 5 Decline | 10 | 25 | 15 | 50 |

#### 6.9.2 Automatic adjustments

Applied **before any score is computed** (prevents tuning weights to flatter a result).
Each source may move any area by at most ±10 points; total per area also capped at ±10;
weights renormalised to 100. Every adjustment is logged with its reason and source.

| Source | Example rules |
|---|---|
| Industry | Banks/insurers: Balance sheet +10. Miners/commodities: Balance sheet +10, Moat −10. Software/brands: Moat +5. Utilities: Management +5 |
| Annual report (agent, cited) | Major refinancing within 24 months: Balance sheet +5–10. Acquisition-led strategy: Management +5–10. Competition as top stated risk: Moat +5–10 |
| Market conditions | Risk-free rate ≥ 4.5%: Balance sheet +5. Stock volatility in top quartile of its market: Balance sheet +5 |

#### 6.9.3 Override

The UI shows: default → each adjustment with reason → final → user override.

### 6.10 Decision rules

#### 6.10.1 Required margin of safety (per stock)

Start at 15%, apply all that match, clamp to 10–40%:

| Factor | Change |
|---|---|
| Phase 1 or 2 | +10 |
| Cyclical industry (miners, energy, airlines, steel, chemicals, autos) | +10 |
| Emerging market listing (India) | +5 |
| ND/EBITDA > 3× | +5 |
| Thin data (< 3 years history or > 2 key inputs n.a.) | +5 |
| Report red flags (per QA-verified flag, max +10) | +5 each |
| Hype check: "priced for perfection" | +10 |
| Hype check: hype not tested but sentiment signals elevated | +5 |
| Wide moat (Moat area ≥ 4) and stable earnings (no loss years, op-margin σ < 3 pts) | −5 |

**Sentiment only ever raises the bar.** No sentiment input may lower the required MoS.
When sentiment is negative (price ≥ 25% below 52-week high, downgrades), the bar is
unchanged and the UI shows a reminder to check whether the fall reflects real deterioration.

#### 6.10.2 Valuation call

Gap = fair value ÷ price − 1. Undervalued if gap ≥ MoS; Overvalued if gap ≤ −MoS; else
Fairly valued. Valuation score = clamp((gap + 0.4) ÷ 0.8 × 5, 0, 5).

#### 6.10.3 Decision

Minimum business score for Buy: 3.5 (user-overridable per stock).

| Condition (in order) | Decision |
|---|---|
| Data gate blocked | No decision ("Blocked", with reasons) |
| Insufficient history | Watch at most |
| Phase 5 and business ≥ 3.5 and Undervalued | Watch ("cheap, sound balance sheet, but shrinking") |
| Phase 5 otherwise | Pass |
| Business ≥ min and Undervalued | Buy |
| Business < 2.5 and Undervalued | Pass ("possible value trap") |
| Business < 2.5 | Pass |
| Overvalued and business ≥ min | Watch ("good business, wait for price") |
| Overvalued | Pass |
| Otherwise | Watch |

The decision displays its reasons, the MoS breakdown, the business-score breakdown, and a
**fragile** flag if the valuation call flips anywhere in the DCF sensitivity grid
(discount ±2 pts × terminal growth ±1 pt), when DCF carries weight.

Judgement-type QA failures (§11.5) attach a **Low confidence** label to the decision.

### 6.11 Hype check (core/hype.py + hype agent)

**Triggered when** any of: price ≥ 90% of 52-week high and 6-month return ≥ 30%; forward or
trailing multiple ≥ 2× peer median; reverse-DCF implied growth ≥ historical growth + 10 pts.
The user can also run it manually.

**Tests (all shown with values and sources):**
1. **Implied growth vs record.** Reverse-DCF growth vs revenue/FCF CAGR.
2. **Base rates.** How often companies sustain the implied growth for 10 years, from
   published research hard-coded in a cited table (v1). The table and its citation live in
   `core/hype_base_rates.py`.
3. **Market-size test.** Revenue required in year 10 at mature margins ÷ TAM (TAM from agent,
   cited). > 50% share required → warning; > 100% → fail.
4. **Peer premium.** Premium to peer median multiples vs growth and margin advantage
   (premium justified if growth-adjusted multiple ≤ peer growth-adjusted median).
5. **Price vs fundamentals.** 12-month price change vs change in forward EPS/revenue estimates.
6. **Scenarios.** Bear/base/bull (agent proposes growth, margin, multiple, probability with
   cited reasoning; user may override); probability-weighted value vs price.

**Verdict:** Priced for perfection (weighted value < price by > MoS, or ≥ 2 tests fail),
Fairly priced, or Overly pessimistic (weighted value > price by > MoS). Effect on MoS per
§6.10.1.

### 6.12 Context analysis ("What's changed around the company")

Categories: company announcements; analyst ratings (counts, targets, upgrades/downgrades in
last 90 days); market and sector (index and sector moves, volatility, rates, FX); local
policy and politics; global (trade, tariffs, geopolitics, commodity prices).

Item schema: `{category, summary, date, source_title, url, sentiment: pos|neg|neutral,
affects: [area|valuation|mos], citation}`. Items without a verified citation are dropped.

### 6.13 Annual and interim reports

- **Auto-fetch:** US 10-K and 10-Q from EDGAR; AU best-effort adapter; extension adapters for
  EU and Japan. Fall back to upload with a clear message.
- **Upload:** PDF, any market. Stored locally, hashed.
- **Processing:** the report locator (Haiku) returns page ranges for: chair/CEO letter,
  business overview, segment information, risk factors, management discussion, capital
  allocation, remuneration. Only those pages go to the report analyst.
- **Reuse:** analysis keyed by document hash; re-runs do not re-read an unchanged report.

### 6.14 UI: Analyse page

Header: name, ticker, sector/industry, price with as-of time, phase (with confidence),
business score, valuation score, decision, expected return, QA confidence, Save button,
**unsaved-changes indicator**.

Tabs (the 7-step order, plus extras):
1. Business: one-sentence "how it makes money" (user), description, revenue and operating
   income chart.
2. Phase: three signals, phase strip, key metric, how to judge management, methods used.
3. Moat: checks, gross margin chart, numbers rating, AI rating with citations, override.
4. Management: checks, share count, SBC, insider ownership, capital returned, AI rating,
   override.
5. Growth & profits: phase checks, margins chart, Dividend Safety score.
6. Risks: all warn/fail checks, red flags, user thesis and thesis-breakers (free text plus a
   list of short breaker phrases used by alerts).
7. Valuation: method table (value, rating, weight), chart vs price, DCF detail and
   sensitivity grid, reverse DCF, expected return, hype check, multiples and peers, MoS
   breakdown.
8. Context: categorised items.
9. QA & sources: gate results, removed claims, reconciliation mismatches, provenance list,
   agents run, cost.

---

## 7. Function 2: Analyse a portfolio

### 7.1 Inputs

- Holdings via manual entry or a documented CSV template: `ticker, units, cost_base_total,
  purchase_date, type (stock|etf|cash), currency`. Cost base and purchase date are optional
  but required for tax flags.
- Cash available to invest.
- Guardrails (optional; starting values in §7.3).
- Marginal tax rate (optional; if absent, tax shown at a range).

### 7.2 Holding types

- **Stocks:** full Function 1 analysis (numbers-only by default; agents for holdings whose
  saved analysis is stale or missing, subject to budget).
- **ETFs:** detected via Yahoo quote type. Not phase-scored. Exposure (sector, country,
  asset class) from Yahoo fund data where available. Treated as a **core block**: target
  weight defaults to current weight unless the user sets one.
- **Cash:** explicit asset; the residual of the allocation.

All portfolio values reported in **AUD** at live FX; per-holding currency shown.

### 7.3 Guardrails (starting values; shown with one-line rationale; user-editable)

| Guardrail | Default | Rationale shown |
|---|---|---|
| Max single stock | 10% | Limits damage from one wrong call |
| Max sector | 30% | Avoids one industry driving results |
| Min holdings for diversification | 15 | Most single-stock risk diversifies by 15–20 holdings |
| Max single country (ex-ETFs) | 70% | Flags home bias; informational |
| Rebalance band | ±2 pts or < A$500 | Avoids churn and brokerage on tiny trades |
| Horizon | 5+ years | Framework assumes long-term holding |

The tool also reports observed patterns (e.g. "80% of value in one country").

### 7.4 Portfolio analysis

Per holding: decision, business score, gap, ER, phase, thesis status, open alerts.
Portfolio: weights by stock, sector, country, currency; effective number of holdings
(1 ÷ Σw²); annualised volatility from 1-year daily returns and covariance; correlation
heatmap; risk contribution per holding; estimated annual income incl. franking (§7.7).

### 7.5 Allocation algorithm (core/allocation.py)

1. **Eligibility:** Pass → target 0 (suggest exit, subject to tax review); Blocked or
   insufficient data → hold at current weight, flagged; Watch → may hold or trim, no adds;
   Buy → may add.
2. **Conviction:** c = max(0, ER − WACC) × (business score ÷ 5). Holdings with c = 0 and
   decision Watch keep current weight capped at guardrails.
3. **Risk adjustment:** raw = c ÷ annualised volatility.
4. **Normalise** raw weights across the investable fraction (total − ETF core block −
   held-at-current).
5. **Apply caps** (stock, sector) by iterative water-filling; excess redistributes
   proportionally; anything unallocable goes to cash.
6. **Bands:** suppress changes inside the rebalance band.
7. **Candidates** (§7.6) enter the same process with current weight 0.

Output: current vs suggested weights, trades (units and A$), reason per change citing the
driving values (e.g. "Trim BHP 18% → 10%: 22% above fair value; above 10% stock cap"),
before/after portfolio metrics, and tax flags. Always labelled analysis, not advice.

### 7.6 Candidate discovery (news- and signal-led; no exchange scan)

1. **Signals** (candidate agent + code): recent announcements and results beats; analyst
   upgrades; director/insider buying (US Form 4 via EDGAR; AU Appendix 3Y best-effort);
   competitors and suppliers of holdings; sectors/countries missing from the portfolio;
   **out-of-favour quality**: quality proxies strong and price ≥ 25% below 52-week high.
   Enabled discovery markets only (AU, US by default).
2. **Quick check** (code, numbers only): market cap ≥ 300m in local currency, average daily
   traded value ≥ 1m, ≥ 3 years statements, phase determinable.
3. **Rank** by numbers-only business score × max(0, ER − WACC), with a diversification
   bonus for filling a portfolio gap.
4. **Full analysis** (with agents) for the top N (default 5, max 10; cost estimate shown first).
5. **Output:** ranked candidates with decision, reasons and citations; dual listings
   deduplicated. News-led bias is countered by the hype check and the out-of-favour signal.

### 7.7 Australian tax flags (core/tax_au.py; AU residency only in v1)

- **CGT:** gain = proceeds − cost base; 50% discount if held > 12 months (individual);
  flag sells within 30 days of the 12-month mark ("wait N days to halve taxable gain").
  Show estimated tax at the user's marginal rate (or a range).
- **Capital losses:** show losses available to offset gains in suggested sells.
- **Franking credits:** grossed-up yield = cash yield ÷ (1 − company tax rate × franking %).
  Franking % estimated from company tax paid vs dividends (labelled estimate) with a user
  field for the actual percentage.
- **US dividends:** 15% withholding with a W-8BEN on file (else 30%); foreign income tax
  offset noted.
- All figures labelled "estimate, not tax advice".

---

## 8. Persistence, saving and re-runs

### 8.1 Save semantics

- **One record per stock, last save only.** Pressing **Save** overwrites the stock's record.
  Nothing is written to the saved record without Save. Unsaved changes are indicated and
  confirmed before navigating away.
- Saved record contains: inputs and all overrides (phase, method weights, area weights,
  area scores, decision thresholds, fair multiples, assumptions, peers), thesis,
  thesis-breaker phrases, the snapshot (key metrics, check statuses, area scores, fair
  value, MoS, decision, price, phase, risk-free rate, report hash), app and logic version.
- Portfolio holdings and guardrails are saved the same way (Save on the Portfolio page).

### 8.2 Re-run behaviour

On re-analysis of a saved stock: load overrides automatically; fetch fresh data; recompute;
compare against the snapshot; show **review prompts** for material changes only:

| Change | Prompt threshold |
|---|---|
| Automatic area rating vs user override | Suggested value moves ≥ 0.75 from the value at save |
| Check status | Any pass → fail, or warn → fail |
| Phase | Any change |
| Fair value | ≥ 15% change |
| Thesis-breaker | Cited match in news or filings |
| New report | New document hash |

Each prompt offers: keep mine / accept suggestion / edit. Prompts pass the re-run gate (§11).

### 8.3 Schema (SQLite)

- `settings(key TEXT PK, value_json)`
- `saved_analysis(symbol PK, saved_at, app_version, logic_version, record_json)`
- `portfolio(id PK, saved_at, holdings_json, guardrails_json)`
- `documents(hash PK, symbol, kind, period, source_url, path, fetched_at)`
- `cache(key PK, fetched_at, ttl_s, payload_json)`
- `alerts(id PK, symbol, trigger_key, trigger_value, urgency, status new|snoozed|dismissed,
  snooze_until, created_at, feedback useful|noise|null)`
- `jobs(id PK, kind, status, progress, started_at, ended_at, result_json, error)`
- `run_log(run_id PK, started_at, ended_at, kind, symbols, sources_json, agents_json,
  qa_json, cost_usd, model_versions_json)`

Migrations are versioned; loaders upgrade old records rather than fail. One-click export and
import of the database from Settings.

---

## 9. Review alerts and scheduler

### 9.1 Triggers (alerts/triggers.py)

Compared against the saved snapshot. σ = annualised volatility from 1-year daily returns.

| Trigger | Condition | Urgency |
|---|---|---|
| Thesis-breaker | Cited match in news/filings (AI, QA-gated) | Urgent |
| Check flips to fail | Any area check pass/warn → fail | Urgent if Balance sheet, else Soon |
| Sharp fall | Price change since save ≤ −max(10%, 1.5 × σ × √(days/252)); ≤ −2× that = Urgent | Soon / Urgent |
| Buy-below reached | Price ≤ fair × (1 − MoS), decision Watch, business ≥ min | Soon |
| Above fair value | Holding price ≥ fair × (1 + MoS) | Soon |
| New results | Statement period newer than snapshot | Soon |
| Phase change | Detected phase ≠ snapshot | Soon |
| Metric move | Gross margin −3 pts; ND/EBITDA crosses 3.5×; share count +5%; dividend cut | Soon |
| Analyst cluster | ≥ 2 downgrades in 30 days | Soon |
| Leadership change | CEO or CFO change announced | Soon |
| Weight breach | Holding > stock cap or sector > sector cap | Soon |
| Staleness | Days since save > phase interval (P1–2: 90, P3: 120, P4: 180, P5: 90) | Routine |
| Rates moved | Market risk-free rate moved ≥ 0.5 pt since save | Routine |
| Market sell-off | Main index (^AXJO, ^GSPC) ≥ 10% below 3-month high | Routine, list-wide |

Reporting cadence follows each company's calendar: US quarterly, ASX half-yearly (seasons
around February and August). Yahoo next-earnings date used where present; flagged
"unconfirmed" when absent.

### 9.2 Behaviour

- Related triggers on one stock are grouped into one item.
- Each item: what changed, old vs new values, source reference, buttons: snooze (7/30/90
  days), dismiss, open re-analysis. Dismissed alerts re-fire only if the value moves further
  by the same threshold again.
- Urgent list capped at 5 visible (rest expandable).
- Feedback: useful / noise per alert; Settings shows noise rates per trigger type and lets the
  user disable trigger types.
- Saving a fresh analysis resets that stock's staleness clock and clears its resolved alerts.

### 9.3 Review page (home)

Opens first. Sections Urgent / Soon / Routine; then a summary of the saved list (decision,
business score, gap, last saved).

### 9.4 Scheduler (alerts/scheduler.py)

- CLI: `python -m app.alerts.scheduler run [--digest]`.
- Run by the OS scheduler (cron/launchd on macOS and Linux, Task Scheduler on Windows);
  README documents setup. Default daily at 18:00 local time; digest weekly.
- Runs code-only triggers for all saved stocks and portfolio holdings. Runs the
  thesis-breaker AI scan only on stocks already flagged by another trigger or with a new
  report/news item since last check (Haiku, QA-gated), subject to the budget cap.
- **Read-only** on saved analyses; writes only to `alerts`, `cache`, `run_log`.
- Sends desktop notification for new Urgent items (plyer). Optional email digest via SMTP
  using credentials in `.env`.
- If the machine was off, the next run catches up; alerts note the delay.

---

## 10. AI agents

### 10.1 Orchestration

Plain Python (`agents/orchestrator.py`) with asyncio. Each agent is a function: typed input
(a brief plus specific documents), typed JSON output validated against a schema. Concurrency
limit configurable (default 5 concurrent API calls). Retries with exponential backoff on
transient errors.

### 10.2 Model configuration

All model IDs and effort settings live in one config (`agents/models.py`), overridable in
Settings. Defaults at time of writing: Haiku `claude-haiku-5-5`, Sonnet
`claude-sonnet-5-5`, Opus `claude-opus-5-5`. **Verify current model IDs and features
against the Anthropic API documentation at build time.** Record model ID per call in
`run_log`.

### 10.3 Agent catalogue

| Agent | Job | Model | Inputs | Output (schema) |
|---|---|---|---|---|
| Peer suggester | Propose 3–6 listed peers | Haiku | Brief | `[{ticker, name, reason}]`, validated by ticker resolution |
| News sorter | Tag headlines: category, sentiment, relevance, affects | Haiku | Brief + headlines | Context items (§6.12) |
| Report locator | Page ranges for key sections | Haiku | Report table of contents/first pages | `{section: [page ranges]}` |
| Report analyst | AI moat and management ratings, red flags, weight-adjustment facts, segments, thesis-breaker matches | Sonnet | Brief + located pages (Citations enabled) | Ratings 0–5 with cited reasons, flags, facts |
| Policy & global | Web search: policy, politics, regulation, trade, macro | Sonnet + web search | Brief (industry, countries of operation) | Context items with citations |
| TAM estimator | TAM, achievable share, mature margin; replacement cost; sum-of-parts inputs | Sonnet (+ web search) | Brief + report pages | Estimates with ranges and citations |
| Hype checker | Scenario inputs (bear/base/bull) | Sonnet | Brief + metrics + context items | Scenario table with cited reasoning |
| Candidate finder | Turn signals into candidate tickers | Sonnet + web search | Portfolio summary (no amounts) + signal data | `[{ticker, signal, citation}]` |
| QA gatekeeper | Claim support, phase-appropriate reasoning, balance, contradictions | Sonnet; Opus for decision-changing items | Claims + cited sources only | Verdicts per claim (§11) |
| Synthesis | Final narrative, resolve conflicts, portfolio reasoning text | Opus, higher effort | Structured outputs only | Narrative with references to underlying citations |

### 10.4 Context rules

1. **Company brief:** a generated summary of ≤ ~1,500 tokens (identity, phase, key metrics,
   thesis, open questions). Agents receive the brief plus only the documents their job needs.
2. **Structured outputs only** between agents. Synthesis never receives raw documents.
3. **Trim before reading:** report analyst reads only located pages.
4. **Prompt caching** for documents used by more than one agent call.
5. **Citations API** enabled on all document inputs; web-search results carry their own
   citations.
6. **Reuse:** document-based results cached by (document hash, agent, prompt version, model);
   re-runs only process new information.
7. **No memory-based claims:** prompts instruct agents to use only provided material and to
   return "not available" otherwise.
8. **Privacy:** the candidate finder receives sectors/countries and tickers, never amounts or
   cost bases. Nothing from the portfolio is sent beyond what an agent needs.

### 10.5 Cost control

Estimate cost before each run (tokens × configured prices) and show it; a monthly budget cap
halts AI calls when reached (numbers-only mode continues, UI explains). Batch API optional
for non-urgent portfolio runs. Per-run cost recorded in `run_log`.

### 10.6 Modes

- **Full:** API key present, budget available.
- **Numbers-only:** no key, budget exhausted, or user choice. All code paths work; AI-derived
  fields show "not run" and their weights renormalise.
- **Offline:** cached data only, staleness banners, no new decisions marked fresh.

---

## 11. QA and gatekeeping

### 11.1 Principle

Deterministic code performs every check with a definite answer. The AI gatekeeper performs
judgement checks only. Code checks run first; AI review runs only on output that passed.

### 11.2 Gate 1: Data gate (before analysis)

Critical: price, shares outstanding, ≥ 1 year of income statement. Freshness within TTL.
Two-source reconciliation (§5.4). Failure of a critical item **blocks** the decision.

### 11.3 Gate 2: Agent output gate (per agent output)

Code checks: schema valid; required fields present; scores in 0–5; weight adjustments
within ±10; every claim has a citation; every cited passage found verbatim in its source
(after whitespace/quote normalisation; PDF citations checked against that page's text);
every number mentioned in agent text matches the data layer within 1% (or 0.5 pt for
percentages); news dates inside the window.

AI gatekeeper checks: the cited passage actually supports the claim; reasoning uses
phase-appropriate standards (§6.5 matrix as checklist); analysis is balanced (both
supporting and contrary evidence considered where present); relevance to the company;
contradictions with other agents or the numbers.

### 11.4 Gate 3: Decision gate

Scores, reasons and decision mutually consistent; no unresolved contradiction between
agents and numbers; fragile-flag computed; for portfolios, all guardrails satisfied and every
suggested change has a cited reason.

### 11.5 Gate 4: Re-run gate

Each review prompt is backed by a real, cited change above threshold; noise suppressed.

### 11.6 Outcomes

| Outcome | When | Action |
|---|---|---|
| Pass | All clear | Used |
| Warning | Minor issue | Used; shown in QA panel |
| Fix | Fixable error | Returned to the agent with specific feedback; max 2 retries |
| Remove | Claim unsupported after retries | Dropped or marked "unverified" (excluded from scores) |
| Block | Critical data or integrity failure | No decision; reasons shown |

**Failure policy (decided):** data-integrity failures (missing critical data, failed
reconciliation beyond tolerance on a value used in the decision, corrupted citations
affecting a score) **block**; judgement-type failures (unsupported reasoning, imbalance,
contradiction) yield the decision with a **Low confidence** label and reasons.

### 11.7 Independence and risk-based review

- Gatekeeper sees claims and cited sources only, never the producer's reasoning.
- Gatekeeper uses a different model from the producer where possible (e.g. Opus reviewing
  Sonnet output for decision-changing items).
- Prompts instruct the gatekeeper to look for faults.
- Sampling: news tags 20% sampled (Haiku); score-affecting output fully reviewed (Sonnet);
  anything that changes a Buy decision or a portfolio allocation fully reviewed by Opus.

### 11.8 QA panel and confidence

Each analysis shows checks run, passes, warnings, removals, mismatches, and an overall
confidence: High (no warnings on score-affecting items), Medium (warnings only), Low (any
judgement failure).

---

## 12. Referencing rules (non-negotiable)

1. Every number displayed carries provenance (§5.5); calculated values show inputs and
   formula on expand.
2. Every AI claim carries a citation verified by Gate 2. Claims without one are removed or
   marked "unverified" and excluded from scoring.
3. Missing values are shown as "not available" with the reason; never estimated silently.
   Estimates (TAM, franking %, forward FCF fallback) are labelled as estimates with method.
4. AI text may not introduce figures that differ from the data layer.
5. The tool states its limits in the UI: references prove a source said something, not that
   the source or the conclusion is right.

---

## 13. Non-functional requirements

| Area | Requirement |
|---|---|
| Deployment | Runs locally on macOS, Linux and Windows; `pip install` + `streamlit run`; no server |
| Privacy | Portfolio and analyses stay local; only needed excerpts sent to the Anthropic API; run log shows what was sent |
| Secrets | `.env` only; never in DB exports, logs or saved records |
| Performance | Single stock numbers-only < 15 s; with agents < 3 min; 20-holding portfolio < 15 min with caching; progress visible throughout |
| Responsiveness | No blocking work in the Streamlit request thread (§3.3) |
| Reliability | Retries with backoff; graceful degradation per source; no crash on missing fields |
| Concurrency | SQLite WAL; atomic writes; scheduler read-only on saved records |
| Versioning | App and logic version on every saved record; migrations for schema changes |
| Auditability | Run log per run: sources, agents, models, QA results, cost; exportable |
| Backups | One-click DB export/import |
| Cost | Pre-run estimate; monthly cap; per-run cost logged |
| Data licensing | yfinance is unofficial: personal use; data layer isolated so a paid provider can replace it |
| Usability | Reasons more prominent than scores; plain-language explanations; light/dark via Streamlit theme |
| Disclaimers | "Decision aid, not financial or tax advice" on Analyse, Portfolio and tax views |

---

## 14. Testing and acceptance

### 14.1 Test layers

1. **Unit tests** for every core function (metrics, phase, each method, ER, MoS rules,
   decision table, allocation, tax).
2. **Golden tests:** hand-calculated fixtures for DCF, reverse DCF, ER, multiples, Graham,
   allocation water-filling, CGT discount; results must match to the cent.
3. **Fixture companies:** synthetic companies for each phase, a bank, a REIT, a miner,
   negative FCF, < 2 years history, non-AUD reporting currency, GBp pricing, missing fields.
   The app must degrade gracefully and never invent values.
4. **Phase benchmark:** ≥ 40 real companies with uncontroversial phases across AU and US;
   target ≥ 80% agreement; misses reviewed and documented.
5. **AI evaluation set** (`tests/eval/`): fixed report excerpts and news with expected
   findings; re-run whenever a model or prompt changes; results recorded with model IDs.
6. **QA seeded-error set:** planted fake citations, wrong numbers, unsupported claims,
   phase-inappropriate reasoning, one-sided analysis. Targets: deterministic checks catch
   ≥ 95%; AI gatekeeper catches ≥ 85% of judgement errors; false-alarm rate ≤ 10%.
7. **Alert fixtures:** saved snapshots plus new data that must fire specific triggers, and
   quiet cases that must not.
8. **End-to-end tests** with mocked network (Streamlit AppTest + HTTP mocks), covering
   analyse, override, save, re-run prompts, portfolio, Review page, scheduler run.
9. **Contract smoke tests** (opt-in, live network): Yahoo, EDGAR return expected shapes;
   reconciliation mismatch rate reported.

### 14.2 Definition of done (every phase)

All tests for the phase pass; no regressions; README updated; the phase is used for real by
the user before the next phase starts; deviations from this spec recorded in
`DECISIONS.md`.

---

## 15. Delivery plan

### Phase 1: Core single-stock engine (numbers-only)
Data layer with provenance, caching and reconciliation; metrics; phase; full method
catalogue except agent-dependent inputs (TAM, replacement cost, sum-of-parts show "needs
agent"); weights matrix; quality checks; numbers-based area ratings; MoS rules (non-agent
factors); ER; decision; Analyse page; citation verifier and Gate 1 + Gate 2 code checks
implemented and unit-tested (ready for agents).
**Accept when:** golden, unit, fixture and phase-benchmark targets met; numbers-only run
< 15 s.

### Phase 2: Persistence, re-runs, alerts
SQLite schema and migrations; Save semantics; overrides persist; re-run comparison and
prompts; Review page; triggers; scheduler CLI; desktop notifications; email digest;
export/import.
**Accept when:** alert fixtures pass; scheduler runs headless; unsaved-change protection works.

### Phase 3: Agents and QA
LLM client with cost tracking and budget cap; brief; report fetch (EDGAR, AU best-effort)
and upload; all agents in §10.3 except candidate finder; context tab; hype check; automatic
weight adjustments; Gates 2–4 with AI gatekeeper; QA panel; synthesis.
**Accept when:** AI eval and seeded-error targets met; agent run < 3 min; numbers-only mode
unaffected.

### Phase 4: Portfolio, discovery, tax
Holdings input and CSV template; ETF and cash handling; portfolio metrics; allocation
algorithm; candidate discovery; AU tax flags; Portfolio page.
**Accept when:** allocation golden tests and guardrail tests pass; 20-holding run < 15 min;
tax golden tests pass.

---

## 16. Known limitations and risks

1. **Scope.** Largest risk. Phased delivery with real use between phases is mandatory.
2. **False precision.** Scores combine many judgement calls; mitigated by breakdowns,
   reasons-first UI and overrides.
3. **Automation bias.** The user may trust scores over reasons; UI design must counter this.
4. **Residual AI error.** A real citation can support a wrong conclusion; the gatekeeper
   reduces but cannot eliminate this.
5. **Data fragility.** yfinance can break or be wrong; isolation, reconciliation and graceful
   degradation mitigate.
6. **Forward estimates thin for small ASX companies;** fallbacks are labelled.
7. **Base-rate data** in v1 is a cited static table, not a live dataset.
8. **Short history** (≈4 years from Yahoo) limits trend reliability.
9. **Advice boundary.** Portfolio output is analysis with reasons; the user decides.

---

## 17. Decision log (agreed during design)

| # | Decision |
|---|---|
| 1 | Runs locally; Streamlit + SQLite + OS scheduler |
| 2 | Lifecycle-phase framework adapted from Brian Feroldi; his method matrix used with our additions |
| 3 | Scores kept (business and valuation, 0–5) with overrides at every level |
| 4 | Moat and management rated by numbers + AI (combined), overridable |
| 5 | Area weights by phase, automatically adjusted (industry, report, market) before scoring, ±10 cap, overridable |
| 6 | Decision rules tailored per stock via MoS factors, clamped 10–40% |
| 7 | Sentiment only raises the bar; hype quantified via hype check |
| 8 | Expected return added and used for portfolio ranking |
| 9 | Annual reports auto-fetched where possible, upload always available |
| 10 | Perplexity Finance and Google Finance (AI) not integrated: no public API; user may use alongside |
| 11 | Agents with model-per-task, parallel execution, minimal shared context |
| 12 | QA gatekeeper with four gates; data-integrity failures block, judgement failures mark Low confidence |
| 13 | Last save only; overwritten on Save; re-runs compare against it and prompt |
| 14 | Discovery is news- and signal-led, AU and US by default, extensible; no exchange scan |
| 15 | Tax: Australia only |
| 16 | Review alerts in-app plus scheduled check with desktop notification and optional email |
| 17 | Every figure and claim referenced; nothing invented |

---

## 18. Prototype

A working prototype (`valuation_tool.zip`: `data.py`, `valuation.py`, `analysis.py`,
`app.py`) implements the data fetch, currency handling, DCF/reverse DCF/multiples/Graham,
phase detection, quality checks and a Streamlit UI. Reuse its tested logic (statement row
mappings, currency normalisation, DCF maths, phase rules) inside the architecture above;
do not keep its single-file UI structure or JSON storage. It has been tested with mocked
data only, never against live Yahoo responses.

---

## 19. Trade history, portfolio performance and what-ifs (added 2026-11-13)

Agreed with the user after v1.0, built out of phase order at their request (DECISIONS.md P-01).

### 19.1 Upload
CSV only: the documented template (`date, ticker, market, side, units, price, brokerage, currency,
fx_rate, notes`) or any broker export through a column mapping that is detected from the headers
and editable. Title lines above the header, day-first dates, signed quantities, currency symbols
and thousands separators are handled. Non-trade rows (dividends, transfers) are skipped and
listed; unreadable rows are listed with line numbers and block the import unless the user
chooses to leave them out. Duplicates of trades already imported are skipped. Trades are stored
in SQLite (`trades`) only on Import; the user can add, delete or replace trades.

### 19.2 Data
Daily close, dividend and split history (Yahoo), FX history to AUD, and profile (sector, type,
beta). Fetched in a background job and cached. Missing history excludes a holding, with the
reason shown; nothing is estimated.

### 19.3 Performance (Sharesight-style)
For any period (presets, Australian financial year 1 July–30 June, or custom dates), in AUD:
capital gain, dividends, currency gain, total return, and a money-weighted return (XIRR),
annualised for periods of a year or more. Charts: market value vs net amount invested vs
cumulative dividends. Breakdowns by holding, market, region, sector, currency and type
(stock/ETF), each with the same components. Franking credits arrive with §7.7 (Phase 4).

### 19.4 What-ifs
A hypothetical purchase (stock, past date, AUD amount or units, optional sell date) runs through
the same engine with real prices, dividends and FX, and can be included in the portfolio view.
Beyond today, optional bear/base/bull scenarios to a chosen future date: base = CAPM cost of
equity, bear/bull = 10th/90th percentiles from realised volatility, each overridable. Labelled as
assumptions, not forecasts.
