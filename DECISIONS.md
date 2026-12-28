# Decisions

Deviations from `SPEC.md`, and readings of it where it leaves something open. Everything
here that is a number is in `app/defaults.toml` and can be changed in a `config.toml`.

**Status: V has confirmed entries 4 and 28.** The rest are what Phase 1 does today, not yet confirmed.

## Needs a decision

| # | Question | What Phase 1 does |
|---|---|---|
| 1 | §5.4 says EDGAR wins a mismatch. §11.6 says a failed reconciliation blocks. Which applies? | EDGAR replaces the Yahoo figure and lowers confidence. Only a share count more than 20% apart blocks |
| 2 | Can a bank or insurer be a Buy when no moat or balance-sheet check can be run (§6.5.4)? | Yes, as the decision table is written, with a "limited applicability" note and Medium confidence |
| 3 | Which weights do the replacement methods for banks and REITs get (§6.5.4)? | They inherit the rating of what they replace. Banks: ROE-based value takes the DCF's rating and P/B takes trailing P/FCF's. REITs: P/B takes the DCF's |
| 5 | Should an old price stop a Buy? §11.2 puts freshness in the data gate, §10.6 allows cached data | If the price cannot be refreshed, a Buy becomes a Watch |
| 6 | Miners' forward P/E: mid-cycle earnings (§6.5.4) or consensus (§6.4)? | Consensus when there is one, otherwise mid-cycle |

## Deviations

| # | Spec | Phase 1 | Why |
|---|---|---|---|
| 4 | §6.3: phase rules | Growth of 10% or more is phase 3 even when 40% or more of cash is paid out. An operating margin below -40% is phase 1 even when revenue is shrinking. **Confirmed by V on 2026-12-28** | The spec's rules matched 73% of [real benchmark companies](tests/benchmark/README.md), below the 80% target. These match 84% |
| 28 | §6.2, §6.3: operating income | EBIT is used, in every year and labelled, when Yahoo worked out operating income itself and shows a loss beside a positive EBIT. Not for financial companies, companies with no industry given, or EBIT above 50% of revenue: those keep the warning, low phase confidence and no Buy. **Confirmed by V on 2026-12-28** | Yahoo shows Woolworths losing 128m beside an EBIT of 1,853m. Endeavour and Xero are alike. Left out: Macquarie (EBIT 296% of revenue) and Soul Patts (99%) |
| 7 | §5.4: EDGAR wins | A debt gap above 25% keeps the Yahoo figure, with a warning | EDGAR debt is added up from several tags, so a large gap usually means different definitions |
| 8 | §18: reuse the prototype's logic | Share count uses Yahoo's implied shares (all classes) before `sharesOutstanding` | The latter covers only the quoted class, which overstates EPS for companies with two classes |
| 9 | §18: reuse the prototype's logic | "Latest" values must all come from the same year | The prototype could pair an old dividend with this year's cash flow |
| 10 | §18: reuse the prototype's logic | Peer multiples are calculated from raw figures instead of Yahoo's ratios, with equity from the balance sheet | Live data showed Yahoo's own book value is wrong for some companies (Berkshire, Toyota's US listing, ResMed's ASX listing) |
| 11 | CLAUDE.md lists the scheduler command under Phase 1 | Not built | SPEC §15 puts it in Phase 2, and the spec wins |

## Readings of the spec

| # | Topic | Reading |
|---|---|---|
| 12 | "Latest" and "trailing" figures (§6.2, §6.4) | The latest full fiscal year, not the last twelve months. Peer multiples from Yahoo are trailing twelve months, so fast growers look slightly less valuable than they are |
| 13 | Phase unknown | Areas weighted equally, no fair value, never a Buy |
| 14 | Generic P/FCF, forward P/FCF and forward P/E (§6.4 gives none) | 15, the same as P/E |
| 15 | Moat scores between the listed points (§6.8) | A straight line between them |
| 16 | Management rating (§6.8) | Plain average of each check (0 to 5) and insider ownership |
| 17 | Methods switched off by sector (§6.5.4) | Banks: all free-cash-flow methods and EV/EBITDA. REITs: all free-cash-flow methods and owner earnings |
| 18 | Banks without operating income | Pre-tax profit stands in for it when detecting the phase, labelled as an estimate |
| 19 | Early DCF growth | Past FCF growth limited to 0-15%, or 6% without a record (from the prototype) |
| 20 | A company worth less than its debt | The method gives 0 and still counts. Dropping it would raise fair value |
| 21 | Dividends, buybacks or debt with no row in a statement that exists | Taken as zero and labelled as an estimate. Debt stays missing if interest was paid |
| 22 | Dividend safety with missing tests | Shown only when at least 4 of 5 tests can be assessed |
| 23 | Consensus EPS with no stated currency | Not used when it could be in a different currency; the labelled fallback applies |
| 24 | Numbers in agent text (§11.3) | Each number must name the fact it states and match that fact, including direction. A number found only in the verified cited passage passes with a warning |
| 25 | "g" in the forward EPS and FCF fallbacks (§6.4) | Revenue growth, as §6.3 defines g |
| 26 | Net debt with zero or negative EBITDA (§6.10.1) | Adds the same +5 as debt above 3x, because §6.7 fails that check |
| 27 | Yahoo gives a row under two names with different years | The name that reaches the newest year is used. The two are never merged |
| 29 | US company when the EDGAR check is not set up | Medium confidence at best |
| 30 | Sensitivity grid (§6.10.3) | Cells with the discount rate less than 1 point above terminal growth are left out, of the table and the "fragile" flag, because the value heads to infinity |
| 31 | No share count in Yahoo's company profile (Woolworths, Macquarie) | The newest count in the balance sheet is used and labelled as an estimate with its date. Blocked only when that is missing too |
| 32 | Price with no stated currency | Blocks the result, because every per-share comparison depends on it |
| 33 | Numbers in agent text written as words ("doubled", "twenty percent") | Rejected, because code cannot check them. Agents must write figures |
| 34 | Limits of the number checks on agent text | Each number is tied to the nearest measure named before it in the clause, or after it if there is none. Unusual wording can still pass or fail wrongly, so the Phase 3 AI gatekeeper must check meaning as well |
| 35 | No industry from the source (Macquarie), a missing year of revenue (WiseTech), or an estimated share count | A warning and a note, and Medium confidence at best. Yahoo sometimes sends these profile fields and sometimes not, so the same company can differ between runs |

## Security

From the security check of 2026-12-28. The app has no login.

| # | Topic | Rule |
|---|---|---|
| S-01 | Network | Listens on localhost only and accepts only local host names (`.streamlit/config.toml`). The app shows a red warning when either setting is missing |
| S-02 | Dependencies | `requirements.lock` and `requirements-dev.lock` pin every package with hashes for macOS, Linux and Windows. Updating is a deliberate step, described in the README |
| S-03 | Text from outside | Escaped before it is shown as Markdown. Currencies must be three-letter codes; anything else counts as not stated |

Rules for later phases, to implement and test in that phase:

| # | Phase | Rule |
|---|---|---|
| S-10 | 2 (export/import) | A database export holds no `.env` value or other secret, tested by planting one. CSV exports neutralise cells starting with `=`, `+`, `-`, `@`, tab or carriage return |
| S-11 | 2 (export/import) | An imported database is untrusted: open it read-only in a separate connection, check `schema_version` and table shapes before copying rows, never load extensions, never run SQL it contains |
| S-12 | 2 (email digest) | SMTP over TLS with certificate verification. Credentials only from `.env`. Digests and desktop notifications hold tickers, alert types and links to the local app, not amounts or cost bases |
| S-13 | 3 (agents) | Reports, news and web results are untrusted and may contain prompt injection. Agents get no tools that change state or reach the file system. Output must match its schema, every claim needs a citation verified by code, and scores and weight adjustments are range-checked. The gatekeeper is a separate call that sees claims and sources only. Poisoned test documents must be caught before Phase 3 is accepted |
| S-14 | 3 (agents) | `ANTHROPIC_API_KEY` only from `.env`, never logged or put in the run log. The monthly budget cap also limits the cost of a manipulated run |
| S-15 | 2 (saving) | The database file is readable only by the user's own account |
| S-16 | 3 (agents) | Text length is capped before the number checks in `app/qa/agent_output.py`, which slow down sharply on very long repetitive text |
