# Phase benchmark

Recorded from Yahoo Finance on 2026-12-28 with `python -m tests.benchmark.record`.
The expected phases in `companies.py` were written before the first run and have not been
changed since. HBI had no statements at Yahoo, which leaves 55 companies.

**Result: 48 of 55 agree (87.3%). The target is 80%, so this is met.**

| Company | Expected | Got | Why |
|---|---|---|---|
| ACHR, QS | 1 | none | Almost no revenue, so growth cannot be measured |
| DDOG, AXON | 3 | 2 | A real, small operating loss |
| TXN | 4 | 5 | Revenue is below its 2022 cyclical peak |
| TCL.AX | 4 | 5 | Revenue fell 2.1% a year; the limit is 2% |
| SIRI | 5 | 4 | Revenue fell 1.7% a year; the limit is 2% |

The rules of SPEC §6.3 as written reached 40 of 55 (72.7%). V chose three changes on
2026-12-28 (DECISIONS.md, entries 4 and 28), measured on the recording of 2026-12-27:

| Rules | Agreement |
|---|---|
| As in the spec | 40 of 55, 72.7% |
| A: growth of 10% or more is phase 3 even when payout is 40% or more | 44 of 55, 80.0% |
| B: an operating margin below -40% is phase 1 even when revenue is shrinking | 42 of 55, 76.4% |
| A and B | 46 of 55, 83.6% |
| **A and B, and EBIT where Yahoo's operating income looks wrong, now in use** | **48 of 55, 87.3%** |

The EBIT change affects WOW.AX and XRO.AX. Recording again the next day with it in use changed
only those two companies.

All three were chosen after seeing the misses, so 87.3% flatters the rules.
