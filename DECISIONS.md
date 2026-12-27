# Decisions

Deviations from `SPEC.md`, and readings of it where it leaves something open. Every value
here is in `app/defaults.toml` and can be changed in a `config.toml`.

**Status: none of these has been confirmed by V yet.** They are what Phase 1 does today.

## Needs a decision

| # | Question | What Phase 1 does |
|---|---|---|
| 1 | §5.4 says EDGAR wins a mismatch. §11.6 says a failed reconciliation blocks. Which applies? | EDGAR replaces the Yahoo figure and lowers confidence. Only a share count more than 20% apart blocks |
| 2 | Can a bank or insurer be a Buy when no moat or balance-sheet check can be run (§6.5.4)? | Yes, as the decision table is written, with a "limited applicability" note and Medium confidence |
| 3 | Which weights do the replacement methods for banks and REITs get (§6.5.4)? | They inherit the rating of what they replace. Banks: ROE-based value takes the DCF's rating and P/B takes trailing P/FCF's. REITs: P/B takes the DCF's |

## Deviations

| # | Spec | Phase 1 | Why |
|---|---|---|---|
| 4 | §5.4: EDGAR wins | A debt gap above 25% keeps the Yahoo figure, with a warning | EDGAR debt is added up from several tags, so a large gap usually means different definitions |
| 5 | §18: reuse the prototype's logic | Share count uses Yahoo's implied shares (all classes) before `sharesOutstanding` | The latter covers only the quoted class, which overstates EPS for companies with two classes |
| 6 | §18: reuse the prototype's logic | "Latest" values must all come from the same year | The prototype could pair an old dividend with this year's cash flow |
| 7 | §18: reuse the prototype's logic | Peer multiples are calculated from raw figures instead of Yahoo's ratios | Yahoo's ratios can mix currencies when a company reports in a different one |
| 8 | CLAUDE.md lists the scheduler command under Phase 1 | Not built | SPEC §15 puts it in Phase 2, and the spec wins |

## Readings of the spec

| # | Topic | Reading |
|---|---|---|
| 9 | "Latest" and "trailing" figures (§6.2, §6.4) | The latest full fiscal year, not the last twelve months. Peer multiples from Yahoo are trailing twelve months, so fast growers look slightly less valuable than they are |
| 10 | Phase unknown | Areas weighted equally, no fair value, never a Buy |
| 11 | Generic P/FCF, forward P/FCF and forward P/E (§6.4 gives none) | 15, the same as P/E |
| 12 | Moat scores between the listed points (§6.8) | A straight line between them |
| 13 | Management rating (§6.8) | Plain average of each check (0 to 5) and insider ownership |
| 14 | Methods switched off by sector (§6.5.4) | Banks: all free-cash-flow methods and EV/EBITDA. REITs: all free-cash-flow methods and owner earnings |
| 15 | Banks without operating income | Pre-tax profit stands in for it when detecting the phase, labelled as an estimate |
| 16 | Early DCF growth | Past FCF growth limited to 0-15%, or 6% without a record (from the prototype) |
| 17 | A company worth less than its debt | The method gives 0 and still counts. Dropping it would raise fair value |
| 18 | Dividends, buybacks or debt with no row in a statement that exists | Taken as zero and labelled as an estimate. Debt stays missing if interest was paid |
| 19 | Dividend safety with missing tests | Shown only when at least 4 of 5 tests can be assessed |
| 20 | Consensus EPS with no stated currency | Not used when it could be in a different currency; the labelled fallback applies |
| 21 | Numbers in agent text (§11.3) | Must match our data. A number found only in the verified cited passage passes with a warning |
