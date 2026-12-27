# Phase benchmark

Recorded from Yahoo Finance on 2026-12-27 with `python -m tests.benchmark.record`.
The expected phases in `companies.py` were written before the first run and have not been
changed since. HBI had no statements at Yahoo, which leaves 55 companies.

**Result: 40 of 55 agree (72.7%). The target is 80%, so this is not met.**

| Company | Expected | Got | Why |
|---|---|---|---|
| NFLX, UBER, LLY, HUB.AX | 3 | 4 | Growing 12% to 32% a year, but paying out over 40% of cash, and that rule comes first |
| RGTI, BRN.AX | 1 | 5 | Tiny early-stage revenue fell, and the decline rule comes before the loss-making rules |
| ACHR, QS | 1 | none | Almost no revenue, so growth cannot be measured |
| DDOG, AXON | 3 | 2 | A real, small operating loss |
| WOW.AX | 4 | 1 | Yahoo's operating income is a loss, its EBIT a clear profit (-128m, 1,853m) |
| XRO.AX | 3 | 2 | The same conflict (-13m, 349m) |
| TXN | 4 | 5 | Revenue is below its 2022 cyclical peak |
| TCL.AX | 4 | 5 | Revenue fell 2.1% a year; the limit is 2% |
| SIRI | 5 | 4 | Revenue fell 1.7% a year; the limit is 2% |

Two rule changes were measured on the same recording. Neither is applied, because they
change SPEC §6.3:

| Rules | Agreement |
|---|---|
| As in the spec | 40 of 55, 72.7% |
| A: growth of 10% or more is phase 3 even when payout is 40% or more | 44 of 55, 80.0% |
| B: an operating margin below -40% is phase 1 even when revenue is shrinking | 42 of 55, 76.4% |
| A and B | 46 of 55, 83.6% |

Separately, using EBIT for the two conflicting companies (DECISIONS.md, question 28) would
match both: 42 of 55 with the spec's rules, 46 with A, 44 with B and 48 (87.3%) with A and B.

These changes were chosen after seeing the misses, so the higher figures flatter them.
