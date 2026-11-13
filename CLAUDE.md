# Working rules for this repository

This repo builds the Stock Analyser described in `SPEC.md`. Read it fully before writing code.

## How to work

- Build strictly in the phase order of SPEC §15. Do not start a phase until the previous
  phase's acceptance criteria pass and the user has confirmed.
- Treat every number in the spec as a configurable default; put thresholds in config, not
  inline.
- Write tests alongside code. A phase is not done until its tests in SPEC §14 pass.
- If the spec is ambiguous or something proves infeasible (e.g. a data source has no stable
  endpoint), stop and ask the user rather than inventing behaviour. Record agreed deviations
  in `DECISIONS.md`.
- Verify Anthropic model IDs and API features (Citations, prompt caching, web search tool,
  Batch API) against current Anthropic documentation before implementing the agent layer.
- Reuse tested logic from the prototype (`valuation_tool.zip`), but follow the architecture
  in SPEC §3.

## Non-negotiables

- Runs locally. No hosted services beyond data sources, the Anthropic API and optional SMTP.
- Code computes, AI reads. No calculations delegated to a model.
- Every figure has provenance; every AI claim has a citation verified by code (SPEC §12).
  Missing data is shown as "not available", never filled in.
- Secrets only in `.env`; never logged, saved or exported.
- No long-running work in the Streamlit request thread.
- Never write to saved analyses except on the user's Save action.

## Commands (to be created in Phase 1)

- `python -m app` (or `streamlit run app/ui/main.py` from the repo root): run the app, localhost only
- `python -m app.alerts.scheduler run [--digest]`: scheduled check
- `pytest`: offline test suite; `pytest -m live`: opt-in live data contract tests
