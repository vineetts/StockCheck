# Stock Analyser

A local app that works through a stock the way a long-term investor would:
understand the business, place it in its lifecycle phase, judge its quality and
value by that phase's standards, then decide Buy, Watch or Pass.

Covers the US, ASX, India (NSE/BSE), Japan and the main European exchanges.

The lifecycle-phase framework and the 7-step order are adapted from Brian Feroldi's
Stock Simplifier (stocksimplifier.com). The thresholds, scoring and valuation
maths are this tool's own.

## Run it

You need Python 3.10 or newer.

```bash
cd valuation_tool
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

It opens at http://localhost:8501. Everything runs on your machine; the only
network calls are to Yahoo Finance for data.

## The seven steps (one tab each)

1. **Business.** Write one sentence on how it makes money. Revenue and operating income history.
2. **Phase.** Three signals place the company: is revenue growing, is it profitable,
   is it returning capital? The phase sets the key metric, how to judge management,
   and which valuation methods count. You can override it in the sidebar.
3. **Moat.** Gross-margin stability as evidence of pricing power, plus your own moat score.
4. **Management.** Share count, stock-based pay, return on invested capital, cash
   returned, insider ownership, plus your own score.
5. **Growth & profits.** Checks that change by phase: growth and narrowing losses for
   hyper growth, margin expansion for operating leverage, dividend cover for capital return.
6. **Risks.** Every weak check in one place, balance-sheet tests, and space for your
   thesis and what would break it.
7. **Valuation.** Phase-weighted fair value, DCF with sensitivity grid, reverse DCF,
   multiples and peers.

## Phases and valuation weights

| Phase | Methods used (default weights) |
|---|---|
| 1. Startup | Price/sales 60, price/gross profit 40 |
| 2. Hyper growth | Price/sales 50, price/gross profit 50 |
| 3. Operating leverage | DCF 30, P/E 20, EV/EBITDA 20, P/S 15, P/GP 15 |
| 4. Capital return | DCF 40, P/E 25, EV/EBITDA 20, Graham 15 |
| 5. Decline | P/B 60, Graham 40 |

Switch to custom weights in the sidebar if you disagree.

## Scores and the decision

- **Business score (0–5):** the automatic checks (pass 1, warning ½, fail 0), averaged.
  If you score moat and management yourself, each counts for 20%.
- **Valuation score (0–5):** the gap to fair value, from 40% overvalued (0) to 40% undervalued (5).
- **Decision:** Buy needs a business score of 3.5+ and an undervalued call. Below 2.5 is a Pass,
  flagged as a possible value trap if it looks cheap. Declining companies need both a sound
  business score and a clear discount, and even then get Watch, not Buy.

Press **Save analysis** to keep the result, your thesis and risks in `my_analyses.json`.
The **My list** view shows everything you've saved, sorted Buy, Watch, Pass.

## Things to know

- **Update the risk-free rates** in `data.py` (`MARKET_DEFAULTS`) to each market's current
  10-year government bond yield. The defaults are approximate.
- **Add peers**, especially for startup and hyper-growth companies. Sales multiples vary hugely
  by industry, and the generic defaults (P/S 3, P/GP 6) are only placeholders.
- **History is short.** Yahoo usually gives 4 years of annual statements, so "trends" are 4-year trends.
- **Banks, insurers and REITs** don't fit revenue, margin or free-cash-flow tests; the app warns you.
- **Currency is handled.** Companies reporting in a different currency from their share price
  are converted at the live FX rate; London prices in pence become pounds.
- **Data quality.** yfinance is an unofficial, free Yahoo Finance API. If every ticker fails,
  run `pip install -U yfinance`. Verify important figures against annual reports.

This is a decision aid, not financial advice.

## Files

- `app.py`: the interface
- `analysis.py`: metrics, phase detection, quality checks, scores and decision
- `valuation.py`: DCF, reverse DCF, multiples, Graham number, verdict
- `data.py`: data fetching, ticker formats, market defaults
