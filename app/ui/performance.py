"""Portfolio performance page (SPEC §19): trade-history upload, Sharesight-style performance with
breakdowns, and what-if positions with bear/base/bull projections."""
from __future__ import annotations

import datetime as dt

import altair as alt
import pandas as pd
import streamlit as st

from app.core import performance as P
from app.core.whatif import run_whatif
from app.data import registry
from app.data.resolve import to_symbol
from app.data.trades import FIELDS, TEMPLATE_CSV, Trade, dedupe, detect_mapping, parse_trades, read_csv
from app.services import Services, history_job
from app.store.trades import WhatIf
from app.ui import fmt

DISCLAIMER = ("Decision aid, not financial or tax advice. Past performance is not a guide to future returns; "
              "projections are assumptions, not forecasts.")
NONE = "— not in file —"


def money(x):
    """Whole dollars, compact enough for metric tiles (the page states that amounts are AUD)."""
    if x is None:
        return fmt.NA
    return f"-${abs(x):,.0f}" if x < 0 else f"${x:,.0f}"


def render(svc: Services):
    st.title("Portfolio performance")
    st.caption(DISCLAIMER)
    trades = svc.trades.list()
    whatifs = svc.whatifs.list()
    tabs = st.tabs(["Performance", "Trades & upload", "What if"])
    with tabs[1]:
        tab_trades(svc, trades)
    mh = ensure_history(svc, trades, whatifs)
    with tabs[0]:
        tab_performance(svc, trades, whatifs, mh)
    with tabs[2]:
        tab_whatif(svc, whatifs, mh)


# ---------------------------------------------------------------------- history (background job)
def ensure_history(svc: Services, trades: list[Trade], whatifs: list[WhatIf]):
    symbols = sorted({t.symbol for t in trades} | {w.symbol for w in whatifs})
    if not symbols:
        return None
    start = min([t.trade_date for t in trades] + [w.buy_date for w in whatifs])
    sig = (tuple(symbols), start, dt.date.today().isoformat())
    ss = st.session_state
    if ss.get("perf_sig") == sig and ss.get("perf_mh") is not None:
        return ss["perf_mh"]
    if ss.get("perf_job_sig") != sig:
        ss["perf_job"] = svc.jobs.submit("history", history_job(svc, symbols, start))
        ss["perf_job_sig"] = sig
    job = ss["perf_job"]
    s = svc.jobs.status(job)
    if s and s.status == "done":
        ss["perf_mh"], ss["perf_sig"] = svc.jobs.result(job), sig
        return ss["perf_mh"]
    poll(svc, job, s)
    return None


def poll(svc: Services, job: str, first):
    @st.fragment(run_every=0.75)
    def _poll():
        s = svc.jobs.status(job)
        if s is None or s.status in ("queued", "running"):
            st.progress(min(max(s.progress if s else 0.0, 0.0), 1.0),
                        text=(s.message if s else "") or "Loading price, dividend and FX history")
            return
        if s.status == "failed":
            st.error(f"Loading history failed: {s.error}")
            return
        st.rerun()
    _poll()


# ---------------------------------------------------------------------- trades and upload
def tab_trades(svc: Services, trades: list[Trade]):
    st.markdown("**Upload trade history** (CSV). Use the template, or any broker's export: map its columns below.")
    st.download_button("Download the CSV template", TEMPLATE_CSV, "trades_template.csv", "text/csv")
    up = st.file_uploader("Trade history CSV", type=["csv", "txt"], key="trade_upload")
    if up is not None:
        upload_flow(svc, up, trades)
    with st.expander("Add a trade by hand"):
        manual_trade(svc)
    st.markdown(f"**Your trades** ({len(trades)})")
    if not trades:
        st.caption("No trades yet.")
        return
    st.dataframe(pd.DataFrame([{"ID": t.id, "Date": t.trade_date, "Symbol": t.symbol, "Type": t.side,
                                "Units": t.units, "Price": t.price, "Brokerage": t.brokerage, "Currency": t.currency,
                                "FX to AUD": t.fx_rate, "Notes": t.notes, "File": t.source_file} for t in trades]),
                 hide_index=True, width="stretch")
    c1, c2 = st.columns(2)
    with c1:
        ids = st.multiselect("Select trades to delete (by ID)", [t.id for t in trades], key="del_ids")
        if st.button("Delete selected", disabled=not ids):
            svc.trades.delete(ids)
            st.rerun()
    with c2:
        sure = st.checkbox("I want to delete every trade", key="del_all_ok")
        if st.button("Delete all trades", disabled=not sure):
            svc.trades.clear()
            st.rerun()


def upload_flow(svc: Services, up, existing: list[Trade]):
    try:
        df = read_csv(up.getvalue())
    except Exception as e:
        st.error(f"Could not read the file as CSV: {e}")
        return
    cols = list(df.columns)
    auto = detect_mapping(cols)
    st.caption(fmt.plain(f"{len(df)} rows, columns: {', '.join(cols)}"))
    c1, c2 = st.columns(2)
    names = {m.key: m.name for m in registry.MARKETS.values()}
    default_market = c1.selectbox("Market for rows without one", list(names), format_func=lambda k: names[k],
                                  key="up_market")
    dayfirst = c2.checkbox("Dates are day-first (31/12/2024)", value=True, key="up_dayfirst")
    st.markdown("**Column mapping** (detected automatically; change any that are wrong)")
    mapping = {}
    grid = st.columns(3)
    for i, (fld, label) in enumerate(FIELDS.items()):
        opts = [NONE] + cols
        default = opts.index(auto[fld]) if auto.get(fld) in cols else 0
        choice = grid[i % 3].selectbox(label, opts, index=default, key=f"map:{up.name}:{fld}")
        mapping[fld] = None if choice == NONE else choice
    res = parse_trades(df, mapping, default_market, dayfirst, up.name, svc.cfg["performance"]["max_upload_rows"])
    new, dup = dedupe(res.trades, existing)
    def n(k, word):
        return f"{k} {word}{'' if k == 1 else 's'}"
    st.markdown(f"**{n(len(res.trades), 'trade')} read**, {n(len(res.errors), 'row')} with errors, "
                f"{dup} already imported (skipped).")
    for w in res.warnings:
        st.warning(fmt.plain(w))
    if res.errors:
        st.error("Rows that could not be read:")
        st.dataframe(pd.DataFrame([{"Line": e.line or "", "Problem": e.message} for e in res.errors]),
                     hide_index=True, width="stretch")
    if new:
        st.dataframe(pd.DataFrame([{"Date": t.trade_date, "Symbol": t.symbol, "Type": t.side, "Units": t.units,
                                    "Price": t.price, "Brokerage": t.brokerage, "Currency": t.currency,
                                    "FX to AUD": t.fx_rate, "Notes": t.notes} for t in new[:200]]),
                     hide_index=True, width="stretch")
    mode = st.radio("Import as", ["Add to my trades", "Replace all my trades"], horizontal=True, key="up_mode")
    skip = st.checkbox("Import the readable rows and leave out the rows with errors", key="up_skip",
                       disabled=not res.errors)
    blocked = bool(res.errors) and not skip
    to_add = res.trades if mode == "Replace all my trades" else new
    if st.button(f"Import {len(to_add)} trade{'' if len(to_add) == 1 else 's'}", type="primary",
                 disabled=blocked or not to_add):
        if mode == "Replace all my trades":
            svc.trades.clear()
        svc.trades.add_many(to_add)
        st.success(f"Imported {len(to_add)} trades.")
        st.rerun()


def manual_trade(svc: Services):
    with st.form("manual_trade", clear_on_submit=True):
        c = st.columns(4)
        names = {m.key: m.name for m in registry.MARKETS.values()}
        mk = c[0].selectbox("Market", list(names), format_func=lambda k: names[k])
        ticker = c[1].text_input("Ticker")
        side = c[2].selectbox("Type", ["BUY", "SELL"])
        d = c[3].date_input("Date", value=dt.date.today(), max_value=dt.date.today())
        c = st.columns(4)
        units = c[0].number_input("Units", min_value=0.0, step=1.0)
        price = c[1].number_input("Price per unit", min_value=0.0, step=0.01, format="%.4f")
        brok = c[2].number_input("Brokerage", min_value=0.0, step=1.0)
        fx = c[3].number_input("FX to AUD (0 = that day's rate)", min_value=0.0, step=0.0001, format="%.4f")
        if st.form_submit_button("Add trade") and ticker.strip() and units > 0:
            svc.trades.add_many([Trade(to_symbol(ticker, mk), d.isoformat(), side, units, price, brok,
                                       registry.MARKETS[mk].currency, fx or None, "added by hand", None, "manual")])
            st.rerun()


# ---------------------------------------------------------------------- performance
def period_picker(first: dt.date, today: dt.date, start_month: int) -> tuple[dt.date, dt.date, str]:
    c1, c2 = st.columns([1, 2])
    mode = c1.radio("Period", ["Preset", "Financial year", "Custom dates"], key="perf_mode")
    if mode == "Preset":
        name = c2.selectbox("Range", P.PRESETS, key="perf_preset")
        s, e = P.preset(name, first, today, start_month)
        return s, e, name
    if mode == "Financial year":
        fys = P.financial_years(first, today, start_month)
        fy = c2.selectbox("Financial year (1 July – 30 June)", fys, format_func=lambda y: f"FY{y}", key="perf_fy")
        s, e = P.fy_bounds(fy, start_month)
        return s, min(e, today), f"FY{fy}" + (" to date" if e > today else "")
    rng = c2.date_input("From – to", value=(first, today), min_value=first - dt.timedelta(days=1),
                        max_value=today, key="perf_custom")
    if isinstance(rng, (tuple, list)) and len(rng) == 2:
        return rng[0], rng[1], f"{rng[0]} – {rng[1]}"
    return first, today, "Since first trade"


def summary_metrics(p: P.Perf):
    c = st.columns(6)
    c[0].metric("Value at end", money(p.value_end), help=f"Value at start {money(p.value_start)}")
    c[1].metric("Capital gain", money(p.capital), fmt.pct(p.component_pct(p.capital), signed=True), delta_color="off")
    c[2].metric("Dividends", money(p.dividends), fmt.pct(p.component_pct(p.dividends), signed=True), delta_color="off")
    c[3].metric("Currency gain", money(p.currency), fmt.pct(p.component_pct(p.currency), signed=True),
                delta_color="off")
    c[4].metric("Total return", money(p.total))
    c[5].metric("Return (annualised)" if p.annualised else "Return (period)", fmt.pct(p.return_pct, signed=True),
                help="Money-weighted (XIRR): counts when and how much you invested. Annualised for periods of a "
                     "year or more.")


def perf_table(rows: list[P.Perf], label: str) -> pd.DataFrame:
    return pd.DataFrame([{label: p.label, "Value at start": round(p.value_start, 2),
                          "Value at end": round(p.value_end, 2), "Bought": round(p.buys, 2),
                          "Sold": round(p.sells, 2), "Capital gain": round(p.capital, 2),
                          "Dividends": round(p.dividends, 2), "Currency gain": round(p.currency, 2),
                          "Total return": round(p.total, 2),
                          "Return %": None if p.return_pct is None else round(p.return_pct * 100, 2)} for p in rows])


def tab_performance(svc: Services, trades: list[Trade], whatifs: list[WhatIf], mh):
    cfg = svc.cfg
    if not trades and not whatifs:
        st.info("Upload your trade history on the Trades & upload tab, or add a what-if, to see performance.")
        return
    if mh is None:
        st.caption("Loading price, dividend and FX history in the background…")
        return
    today = dt.date.today()
    include_wi = st.checkbox("Include what-if positions", key="perf_incl_wi", disabled=not whatifs,
                             help="Adds your what-ifs as if you had bought them (no brokerage).")
    all_trades = list(trades)
    if include_wi:
        from app.core.whatif import to_trades
        for w in whatifs:
            wt, _ = to_trades(w, mh, today)
            if wt:
                all_trades += wt
    if not all_trades:
        st.info("No trades yet.")
        return
    port = P.build_portfolio(all_trades, mh, today)
    for sym, why in port.excluded.items():
        st.warning(f"**{fmt.plain(sym)}** left out: {fmt.plain(why)}. Totals exclude it.")
    if not port.holdings:
        return
    first = min(h.first_date for h in port.holdings.values()).date()
    sm = cfg["performance"]["fy_start_month"]
    s, e, label = period_picker(first, today, sm)
    p = P.performance(port, s, e, cfg=cfg)
    st.markdown(f"#### {label}: {p.start.date()} to {p.end.date()} · amounts in AUD")
    summary_metrics(p)
    df = P.value_series(port, s, e)
    if not df.empty:
        long = df.melt("date", ["value", "invested", "dividends"], var_name="Series", value_name="AUD")
        long["Series"] = long["Series"].map({"value": "Market value", "invested": "Net amount invested",
                                             "dividends": "Dividends received (cumulative)"})
        st.altair_chart(alt.Chart(long).mark_line().encode(
            x=alt.X("date:T", title=None), y=alt.Y("AUD:Q", title="AUD"), color="Series:N",
            tooltip=["date:T", "Series", alt.Tooltip("AUD:Q", format=",.0f")]), width="stretch")
    st.markdown("**Breakdown**")
    by = st.selectbox("Group by", list(P.GROUPINGS), format_func=lambda k: P.GROUPINGS[k], key="perf_by")
    groups = P.breakdown(port, s, e, by, cfg)
    table = perf_table(groups, P.GROUPINGS[by])
    st.dataframe(table, hide_index=True, width="stretch")
    if len(groups) > 1:
        st.altair_chart(alt.Chart(table).mark_bar().encode(
            x=alt.X("Total return:Q", title="Total return (AUD)"), y=alt.Y(f"{P.GROUPINGS[by]}:N", sort="-x",
                                                                           title=None),
            tooltip=[P.GROUPINGS[by], alt.Tooltip("Total return:Q", format=",.0f"), "Return %"]), width="stretch")
        alloc = table[table["Value at end"] > 0]
        if not alloc.empty:
            st.altair_chart(alt.Chart(alloc).mark_arc(innerRadius=60).encode(
                theta="Value at end:Q", color=f"{P.GROUPINGS[by]}:N",
                tooltip=[P.GROUPINGS[by], alt.Tooltip("Value at end:Q", format=",.0f")]), width="content")
    st.caption("Values at each day's close in AUD at that day's FX. Brokerage is part of cost. Dividends are "
               "cash dividends from Yahoo history at the ex-date (franking credits are not included yet). "
               f"Prices and FX: Yahoo Finance, fetched {mh.fetched_at}.")


# ---------------------------------------------------------------------- what-ifs
def tab_whatif(svc: Services, whatifs: list[WhatIf], mh):
    st.markdown("**What if I had bought…?** Pick a stock and a past date. Real prices, dividends and FX run to "
                "today (or your sell date). Add a future date to see bear, base and bull scenarios.")
    with st.form("whatif_form", clear_on_submit=True):
        c = st.columns(4)
        names = {m.key: m.name for m in registry.MARKETS.values()}
        mk = c[0].selectbox("Market", list(names), format_func=lambda k: names[k])
        ticker = c[1].text_input("Ticker")
        buy = c[2].date_input("Bought on", value=dt.date.today() - dt.timedelta(days=365 * 3),
                              max_value=dt.date.today())
        amount = c[3].number_input("Amount invested (AUD)", min_value=0.0, value=10000.0, step=1000.0)
        c = st.columns(4)
        units = c[0].number_input("…or units (overrides amount)", min_value=0.0, step=1.0)
        sell_on = c[1].checkbox("Sold on a date")
        sell = c[2].date_input("Sold on", value=dt.date.today(), max_value=dt.date.today())
        project = c[3].date_input("Project to (optional, future)", value=None,
                                  min_value=dt.date.today() + dt.timedelta(days=1))
        st.caption("Optional scenario overrides, annual %. Leave blank for the defaults: base = the stock's CAPM "
                   "cost of equity; bear/bull = 10th/90th percentile from its volatility.")
        c = st.columns(3)
        bear = c[0].text_input("Bear %")
        base = c[1].text_input("Base %")
        bull = c[2].text_input("Bull %")
        if st.form_submit_button("Add what-if") and ticker.strip():
            def pct(x):
                try:
                    return float(x) / 100 if str(x).strip() else None
                except ValueError:
                    return None
            svc.whatifs.add(WhatIf(to_symbol(ticker, mk), buy.isoformat(), amount or None, units or None,
                                   sell.isoformat() if sell_on else None,
                                   project.isoformat() if project else None, pct(bear), pct(base), pct(bull)))
            st.rerun()
    if not whatifs:
        st.caption("No what-ifs yet.")
        return
    if mh is None:
        st.caption("Loading price history in the background…")
        return
    for w in whatifs:
        r = run_whatif(w, mh, svc.cfg)
        with st.container(border=True):
            head = f"**{fmt.plain(w.symbol)}** bought {w.buy_date}" + (f", sold {w.sell_date}" if w.sell_date else "")
            st.markdown(head)
            if not r.ok:
                st.warning(f"Not available: {fmt.plain(r.reason)}")
            else:
                p = r.perf
                c = st.columns(5)
                c[0].metric("Invested", money(p.buys + p.value_start))
                c[1].metric("Value now" if not w.sell_date else "Sale proceeds",
                            money(p.value_end if not w.sell_date else p.sells))
                c[2].metric("Dividends", money(p.dividends))
                c[3].metric("Total return", money(p.total))
                c[4].metric("Return (annualised)" if p.annualised else "Return (period)",
                            fmt.pct(p.return_pct, signed=True))
                whatif_chart(r)
                for a in r.assumptions:
                    st.caption(a)
                if r.scenarios:
                    st.dataframe(pd.DataFrame([{"Scenario": sc.name, f"Value on {w.projection_date}": round(sc.end_value),
                                                "Basis": sc.basis} for sc in r.scenarios]),
                                 hide_index=True, width="stretch")
            if st.button("Remove", key=f"wi_del_{w.id}"):
                svc.whatifs.delete(w.id)
                st.rerun()


def whatif_chart(r):
    rows = [{"date": d, "AUD": v, "Line": "Actual value"} for d, v in zip(r.series["date"], r.series["value"])]
    for sc in r.scenarios:
        rows += [{"date": pd.Timestamp(d), "AUD": v, "Line": f"{sc.name} (assumption)"} for d, v in sc.path]
    if not rows:
        return
    df = pd.DataFrame(rows)
    st.altair_chart(alt.Chart(df).mark_line().encode(
        x=alt.X("date:T", title=None), y=alt.Y("AUD:Q", title="AUD"),
        color=alt.Color("Line:N", scale=alt.Scale(domain=["Actual value", "Bear (assumption)", "Base (assumption)",
                                                           "Bull (assumption)"])),
        strokeDash=alt.condition(alt.datum.Line == "Actual value", alt.value([1, 0]), alt.value([5, 4])),
        tooltip=["date:T", "Line", alt.Tooltip("AUD:Q", format=",.0f")]), width="stretch")
