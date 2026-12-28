"""Analyse page (SPEC §6.14). All calculations live in app.core; this only displays them."""
from __future__ import annotations

import time

import altair as alt
import pandas as pd
import streamlit as st

from app.config import config
from app.core.analysis import Analysis, analyse
from app.core.methods.catalogue import MULTIPLE_NAMES, NAMES
from app.core.overrides import Overrides
from app.core.phase import PHASES
from app.core.weights import AREAS
from app.data.company import Company
from app.data.registry import market_of, markets, to_symbol
from app.data.service import Peer
from app.ui import runtime
from app.ui.fmt import big, growth_label, md, money, pct, pts, score, signed_pct, status, tree, when

DISCLAIMER = "Decision aid, not financial or tax advice."
CREDIT = ("The lifecycle phases, the order of steps and the phase-to-method matrix are adapted from Brian Feroldi's "
          "Stock Simplifier (stocksimplifier.com). Thresholds, scoring and all other methods are this tool's own.")
BLUE, ORANGE, AQUA = "#3987e5", "#d95926", "#199e70"


# ---------------------------------------------------------------- page
def page():
    st.title("Analyse a stock")
    st.caption(f"{DISCLAIMER} {CREDIT}")
    # Streamlit forgets a widget that is not on screen. Touching the per-stock values keeps
    # overrides and notes through a refresh, a change of peers, or a visit to another stock.
    for key in [k for k in st.session_state if isinstance(k, str) and "|" in k]:
        st.session_state[key] = st.session_state[key]
    _stock_picker()
    job_id = st.session_state.get("job")
    if job_id:
        _wait(job_id)
        return
    if st.session_state.get("job_error"):
        st.error(f"Could not load this stock. {md(st.session_state.job_error)}")
    data = st.session_state.get("data")
    if not data:
        st.info("Choose a market and enter a ticker in the sidebar to start.")
        return
    company = Company.from_dict(data["company"])
    peers = [Peer.from_dict(p) for p in data["peers"]]
    ov = _overrides(company, peers)
    a = analyse(company, peers, ov)
    _header(a)
    tabs = st.tabs(["Business", "Phase", "Moat", "Management", "Growth & profits", "Risks", "Valuation", "Context",
                    "QA & sources"], key="tabs")
    for tab, draw in zip(tabs, (_business, _phase, _moat, _management, _growth, _risks, _valuation, _context, _qa)):
        with tab:
            draw(a)


def _start(symbol: str, peers: list[str], force=False):
    st.session_state.update(job=runtime.fetch_job(symbol, peers, force), job_error=None, job_started=time.time(),
                            symbol=symbol, peer_list=peers)


def _stock_picker():
    ms = markets()
    with st.sidebar:
        st.header("Stock")
        with st.form("stock", border=False):
            key = st.selectbox("Market", list(ms), format_func=lambda k: ms[k].name)
            raw = st.text_input("Ticker", key="ticker", placeholder=f"e.g. {ms[key].example}",
                                help="A local code such as BHP, or a full Yahoo symbol such as BHP.AX.")
            peers_raw = st.text_input("Peer tickers, separated by commas", key="peers",
                                      help="Used for fair multiples and the margin comparison. Same market, or full Yahoo symbols.")
            go = st.form_submit_button("Analyse", type="primary", width="stretch")
        if go:
            symbol = to_symbol(raw, ms[key])
            peers = list(dict.fromkeys(s for p in peers_raw.split(",") if (s := to_symbol(p, ms[key])) and s != symbol))
            if symbol:
                _start(symbol, peers)
                st.rerun()
            st.warning("Enter a ticker, such as " + ms[key].example + ".")
        with st.expander("Find a ticker by name"):
            name = st.text_input("Company name")
            if st.button("Search") and name.strip():
                st.session_state.search_job = runtime.services()[1].submit(
                    "search", lambda progress: runtime.services()[0].search(name))
            _search_results()


@st.fragment(run_every=0.5)
def _poll_search():
    job = runtime.services()[1].get(st.session_state.search_job)
    if job["status"] in ("done", "failed"):
        st.session_state.search_result = job
        st.session_state.pop("search_job")
        st.rerun()
    st.caption("Searching…")


def _search_results():
    if st.session_state.get("search_job"):
        _poll_search()
        return
    job = st.session_state.get("search_result")
    if job and job["status"] == "failed":
        st.warning("The search did not work. " + md(job["error"]))
    elif job:
        for r in job["result"]:
            st.markdown(f"**{md(r['symbol'])}** {md(r['name'])} ({md(r['exchange'])})")
        if not job["result"]:
            st.caption("No listed companies found.")


@st.fragment(run_every=0.5)
def _wait(job_id: str):
    """Poll the background job; the request thread never waits for the network."""
    job = runtime.services()[1].get(job_id)
    late = time.time() - st.session_state.job_started > config()["jobs"]["timeout_s"]
    if job and job["status"] in ("queued", "running") and not late:
        st.info(f"{md(st.session_state.symbol)}: {job['progress']}…")
        return
    st.session_state.pop("job")
    if job and job["status"] == "done":
        st.session_state.data = job["result"]
    else:
        st.session_state.pop("data", None)
        st.session_state.job_error = ("It took too long. Try again." if late or not job else job["error"])
    st.rerun()


# ---------------------------------------------------------------- overrides
def _overrides(c: Company, peers: list) -> Overrides:
    """Sidebar controls. Each starts at the automatic value and only counts once changed."""
    k = f"{c.symbol}|"
    base = analyse(c, peers)
    ov = Overrides()
    market = market_of(c.symbol)

    def number(label, auto, key, scale=100.0, step=0.1, digits=1, **kw):
        """Empty means automatic, so refreshed data can never be mistaken for an override."""
        hint = "automatic" if auto is None else f"automatic, {auto * scale:.{digits}f}"
        got = st.number_input(label, value=None, step=step, key=k + key, placeholder=hint, **kw)
        return None if got is None else got / scale

    with st.sidebar:
        st.header("Your overrides")
        st.caption("An empty box uses the automatic value shown in it. Saving arrives in Phase 2.")
        with st.expander("Phase"):
            auto = base.phase.detected
            pick = st.selectbox("Lifecycle phase", [0, *PHASES], key=k + "phase",
                                format_func=lambda n: f"{n}. {PHASES[n]['name']}" if n else
                                f"Automatic ({PHASES[auto]['name'] if auto else 'not enough data'})")
            ov.phase = pick or None
        if ov.phase:
            base = analyse(c, peers, Overrides(phase=ov.phase))
        with st.expander("Discount rate"):
            r = base.rates
            ov.rf = number("Risk-free rate (%)", r["rf"].value, "rf", min_value=0.0, max_value=30.0,
                           help="Approximate default. Check the current 10-year government bond yield.")
            ov.erp = number("Equity risk premium (%)", r["erp"].value, "erp", min_value=0.0, max_value=30.0)
            ov.beta = number("Beta", r["beta"].value, "beta", 1.0, 0.05, 2, min_value=0.0, max_value=5.0)
            ov.tax = number("Tax rate (%)", r["tax"].value, "tax", step=1.0, min_value=0.0, max_value=60.0)
            ov.kd = number("Cost of debt (%)", r["kd"].value, "kd", min_value=0.0, max_value=40.0)
            ov.wacc = number("Discount rate (%), replaces all of the above", r["wacc"].value, "wacc", min_value=0.1, max_value=60.0)
        with st.expander("Cash-flow forecast"):
            names = {"auto": "Automatic", "latest": "Latest year", "avg3": "3-year average", "average": "Average of all years"}
            ov.fcf_base = st.selectbox("Starting free cash flow", list(names), format_func=names.get, key=k + "base")
            ov.growth = number("Early growth (%)", base.valuation.growth.value, "g", step=0.5, min_value=-50.0, max_value=100.0)
            years = config()["valuation"]["forecast_years"]
            got = st.slider("Forecast years", 5, 15, years, key=k + "years")
            ov.years = got if got != years else None
            ov.terminal_growth = number("Long-run growth (%)", market.tg, "tg", min_value=-5.0, max_value=10.0)
            fade = st.checkbox("Fade growth to the long-run rate", value=config()["valuation"]["fade"], key=k + "fade")
            ov.fade = fade if fade != config()["valuation"]["fade"] else None
            capex = st.number_input(f"Maintenance capex, millions of {c.currency}", value=None, min_value=0.0, key=k + "mcx",
                                    placeholder="automatic, equal to D&A")
            ov.maintenance_capex = None if capex is None else capex * 1e6
        with st.expander("Fair multiples"):
            for key, name in MULTIPLE_NAMES.items():
                v = number(f"Fair {name}", base.valuation.multiples[key].value, "m_" + key, 1.0, 0.5, min_value=0.0)
                if v is not None:
                    ov.fair_multiples[key] = v
        with st.expander("Method weights"):
            if st.toggle("Use my own weights", key=k + "wm"):
                ov.method_weights = {m: st.slider(NAMES[m], 0, 100, round(base.weights[m] * 100), key=f"{k}{base.phase.phase}w_{m}")
                                     for m in NAMES}
        with st.expander("Area weights and scores"):
            if st.toggle("Use my own area weights", key=k + "aw"):
                ov.area_weights = {a: st.slider(f"{a} weight", 0, 100, round(base.default_area_weights[a] * 100),
                                                key=f"{k}{base.phase.phase}a_{a}") for a in AREAS}
                if not sum(ov.area_weights.values()):
                    st.warning("All weights are zero, so the defaults are used.")
            for area in AREAS:
                got = st.number_input(f"{area} score", 0.0, 5.0, value=None, step=0.5, key=k + "s_" + area,
                                      placeholder=f"suggested {score(base.areas[area].suggested)}")
                if got is not None:
                    ov.area_scores[area] = got
        with st.expander("Decision thresholds"):
            ov.min_business = number("Business score needed for a Buy", base.min_business, "minb", 1.0, 0.1,
                                     min_value=0.0, max_value=5.0)
            ov.mos = number("Margin of safety (%)", base.mos.required, "mos", step=1.0, digits=0, min_value=0.0, max_value=90.0)
        with st.expander("Inputs agents will supply later"):
            st.caption("Total addressable market. All five are needed.")
            tam = {"tam": st.number_input(f"Market size, billions of {c.currency}", value=None, min_value=0.0, key=k + "tam"),
                   "share": st.number_input("Achievable share (%)", value=None, min_value=0.0, max_value=100.0, key=k + "tsh"),
                   "margin": st.number_input("Mature net margin (%)", value=None, min_value=0.0, max_value=100.0, key=k + "tmg"),
                   "pe": st.number_input("Mature P/E", value=None, min_value=0.0, key=k + "tpe"),
                   "years": st.number_input("Years to maturity", value=None, min_value=1, max_value=40, key=k + "tyr")}
            if all(v is not None for v in tam.values()):
                ov.tam = {**tam, "tam": tam["tam"] * 1e9, "share": tam["share"] / 100, "margin": tam["margin"] / 100}
            ov.replacement_value = st.number_input(f"Replacement cost per share ({c.currency})", value=None, min_value=0.0, key=k + "rep")
            ov.sum_of_parts_value = st.number_input(f"Sum of parts per share ({c.currency})", value=None, min_value=0.0, key=k + "sop")
    return ov


# ---------------------------------------------------------------- header
def _header(a: Analysis):
    c, ph = a.company, a.phase
    left, right = st.columns([5, 1], vertical_alignment="center")
    left.subheader(f"{md(c.name)} ({md(c.symbol)})")
    right.button("Refresh data", width="stretch", on_click=_start, args=(c.symbol, st.session_state.get("peer_list", []), True))
    price = c.fact("price")
    left.caption(md(", ".join(x for x in (c.sector, c.industry, f"price as of {when(price.as_of)}" if price.as_of else "",
                                         f"reports in {c.fin_currency}, shown in {c.currency}" if c.fin_currency != c.currency else "") if x)))
    stale = [s.name for s in c.sources if s.status == "stale"]
    # Always-present containers, so a message appearing does not reset the open tab below.
    alerts = st.container()
    changed = a.overrides.active()
    if changed:
        alerts.warning(f"This result rests on your overrides: {', '.join(changed)}.")
    if stale:
        alerts.warning(f"Some data could not be refreshed and is out of date: {', '.join(stale)}. Do not treat this decision as current.")

    d = a.decision
    box = {"Buy": st.success, "Watch": st.info, "Pass": st.error, "Blocked": st.error}[d.label]
    box(f"**{d.label}.** {md(d.reason)}\n\n" + "\n".join(f"- {md(x)}" for x in d.detail))

    row = st.columns(4)
    label = PHASES[ph.phase]["name"] if ph.phase else "not enough history"
    row[0].metric("Phase", f"{ph.phase} of 5" if ph.phase else "Unknown",
                  label + {"low": ", near a boundary", "user": ", set by you"}.get(ph.confidence, ""),
                  delta_color="off", delta_arrow="off")
    row[1].metric("Business score", score(a.business.value))
    row[2].metric("Valuation score", score(a.valuation_score), a.call, delta_color="off", delta_arrow="off")
    er = a.valuation.expected_return
    row[3].metric("Expected return", f"{pct(er.value)} a year" if er.ok else "not available",
                  None if not er.ok or a.weights.get("dcf") else "indicative", delta_color="off", delta_arrow="off")
    row = st.columns(4)
    row[0].metric("Price", money(price.value, c.currency))
    row[1].metric("Fair value", money(a.fair.value, c.currency), "fragile" if a.fragile else None, delta_color="off", delta_arrow="off")
    row[2].metric("Gap to fair value", signed_pct(a.gap.value), f"needs {pct(a.mos.required, 0)}", delta_color="off", delta_arrow="off")
    row[3].metric("QA confidence", a.confidence, "with your overrides" if changed else None, delta_color="off", delta_arrow="off")
    _figures("How the headline figures were calculated",
             [("Business score", a.business, None), ("Fair value", a.fair, None), ("Gap", a.gap, pct),
              ("Expected return", er, pct), ("Price", price, None)])
    notes = st.container()
    if a.notes:
        with notes.expander("What to know about this analysis", expanded=True):
            for n in a.notes:
                st.markdown(f"- {md(n)}")


def _figures(title: str, items):
    """Provenance on expand: formula, inputs and sources for each figure."""
    with st.expander(title):
        st.markdown("\n".join(line for name, fig, fmt in items for line in tree(fig, name, fmt)))


# ---------------------------------------------------------------- charts
def _frame(a: Analysis, keys: dict[str, str], scale=1.0) -> pd.DataFrame:
    rows = [{"Year": p[:4], "Series": label, "Value": f.value / scale}
            for key, label in keys.items() for p, f in (a.metrics.series.get(key) or {}).items()]
    return pd.DataFrame(rows, columns=["Year", "Series", "Value"])


def _chart(df: pd.DataFrame, title: str, fmt: str, kind="line", colours=(BLUE, ORANGE, AQUA)):
    if df.empty:
        st.caption(f"{title}: not available.")
        return
    names = list(dict.fromkeys(df["Series"]))
    colour = alt.Color("Series:N", sort=names, title=None, legend=alt.Legend(orient="top") if len(names) > 1 else None,
                       scale=alt.Scale(domain=names, range=list(colours[:len(names)])))
    enc = dict(x=alt.X("Year:O", title=None, axis=alt.Axis(labelAngle=0)),
               y=alt.Y("Value:Q", title=None, axis=alt.Axis(format=fmt, tickCount=5)), color=colour,
               tooltip=["Series", "Year", alt.Tooltip("Value:Q", format=fmt)])
    ch = alt.Chart(df, title=title, height=260)
    if kind == "bar":
        ch = ch.mark_bar(cornerRadiusEnd=4).encode(**enc, xOffset=alt.XOffset("Series:N", sort=names))
    else:
        ch = ch.mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=64)).encode(**enc)
    st.altair_chart(ch, width="stretch")


def _checks(a: Analysis, area: str):
    rows = [c for c in a.checks if c.area == area]
    if not rows:
        st.caption("No automatic checks apply here for this phase.")
    for c in rows:
        st.markdown(f"{status(c.status)} **{c.name}**: {md(c.text)}  \n{c.why} :gray[({md(c.threshold)})]")
    if rows:
        _figures("Figures and sources", [(c.name, c.figure, None) for c in rows])


def _area(a: Analysis, area: str):
    s = a.areas[area]
    left, right = st.columns(2)
    left.metric(f"{area} score" + (" (yours)" if s.overridden else ""), score(s.final),
                f"suggested {score(s.suggested)}" if s.overridden else None, delta_color="off", delta_arrow="off")
    right.metric("Weight in business score", pct(a.area_weights[area], 0))
    if s.suggested is None:
        st.caption(f"Not scored: {s.reason}.")


def _parts(a: Analysis, area: str):
    st.markdown("**What makes up the score**")
    st.dataframe(pd.DataFrame([{"Part": p.name, "Score": score(p.score), "Evidence": p.text} for p in a.areas[area].parts]),
                 hide_index=True, width="stretch")
    st.caption("AI rating: not run. It arrives in Phase 3, so the score uses the numbers only.")


# ---------------------------------------------------------------- tabs
def _business(a: Analysis):
    c = a.company
    st.text_input("In one sentence, how does it make money?", key=c.symbol + "|sentence",
                  help="Kept for this session only until saving arrives in Phase 2.")
    st.markdown(md(c.summary) if c.summary else "Description: not available.")
    peak = max((abs(f.value) for k in ("revenue", "operating_income") for f in a.metrics.series.get(k, {}).values()), default=0)
    size, unit = (1e9, "billions") if peak >= 1e9 else (1e6, "millions")
    _chart(_frame(a, {"revenue": "Revenue", "operating_income": "Operating income"}, size),
           f"Revenue and operating income, {unit} of {c.currency}", ",.1f", "bar")
    m = a.metrics
    _figures("Figures and sources", [("Revenue", m["revenue"], big), ("Revenue growth a year", m["revenue_cagr"], pct),
                                     (growth_label(m["revenue_yoy"].period), m["revenue_yoy"], pct), ("Operating income", m["operating_income"], big),
                                     ("Net margin", m["net_margin"], pct)])


def _phase(a: Analysis):
    ph = a.phase
    cols = st.columns(5)
    for n, col in zip(PHASES, cols):
        name = f"{n}. {PHASES[n]['name']}"
        col.markdown(f":blue-background[**{name}**]" if n == ph.phase else f":gray[{name}]")
    st.markdown(ph.reason)
    for s in ph.signals:
        mark = {True: "Yes", False: "No", None: "Unknown"}[s["yes"]]
        st.markdown(f"**{s['question']}** {mark}: {md(s['text'])}")
    if ph.confidence == "low":
        st.warning("The figures sit close to a phase boundary. Confirm this phase, or set it in the sidebar.")
    if ph.phase:
        p = PHASES[ph.phase]
        st.markdown(f"**Value comes from:** {p['value_from']}\n\n**Key metric:** {p['key_metric']}\n\n"
                    f"**Judge management** {p['judge_mgmt']}.\n\n**Valuation:** {p['value_note']}")
        st.markdown("**Methods that count in this phase:** " + (", ".join(NAMES[k] for k, r in a.ratings.items() if r) or "none"))
    _figures("Figures and sources", [(s["question"], s["figure"], pct) for s in ph.signals])
    st.caption(CREDIT)


def _moat(a: Analysis):
    _area(a, "Moat")
    _checks(a, "Moat")
    _chart(_frame(a, {"gross_margin": "Gross margin"}), "Gross margin", ".0%")
    _parts(a, "Moat")


def _management(a: Analysis):
    _area(a, "Management")
    _checks(a, "Management")
    _chart(_frame(a, {"shares": "Shares"}, 1e6), "Shares on issue, millions", ",.0f")
    _parts(a, "Management")
    m = a.metrics
    _figures("Capital returned and ownership", [("Dividends", m["dividends"], big), ("Buybacks", m["buybacks"], big),
             ("Share of operating cash flow returned", m["capital_return_ratio"], pct),
             ("Insider ownership", a.company.fact("insider_pct"), pct)])


def _growth(a: Analysis):
    _area(a, "Growth & profits")
    _checks(a, "Growth & profits")
    _chart(_frame(a, {"gross_margin": "Gross margin", "op_margin": "Operating margin", "fcf_margin": "FCF margin"}), "Margins", ".0%")
    d = a.dividend
    st.markdown("**Dividend safety**")
    if d.tests:
        st.metric("Dividend safety score", f"{d.score} / 5" if d.score is not None else "not available",
                  f"{d.assessed} of 5 tests assessed", delta_color="off", delta_arrow="off")
        for name, ok, text in d.tests:
            st.markdown(f"{status('na' if ok is None else 'pass' if ok else 'fail')} {name}: {md(text)}")
    if d.score is None:
        st.caption(f"Not scored: {d.reason}.")


def _risks(a: Analysis):
    _area(a, "Balance sheet")
    _checks(a, "Balance sheet")
    st.markdown("**Every weak check in one place**")
    weak = [c for c in a.checks if c.status in ("fail", "warn")]
    for c in sorted(weak, key=lambda c: c.status):
        st.markdown(f"{status(c.status)} **{c.area}: {c.name}**: {md(c.text)}")
    if not weak:
        st.caption("No failing or warning checks.")
    st.caption("Report red flags: not run. They arrive with the report agent in Phase 3.")
    st.text_area("Your thesis", key=a.company.symbol + "|thesis")
    st.text_area("What would break it? One short phrase per line", key=a.company.symbol + "|breakers",
                 help="Kept for this session only until saving arrives in Phase 2.")


def _valuation(a: Analysis):
    c, v = a.company, a.valuation
    rows = [{"Method": NAMES[k], "Value per share": money(f.value, c.currency), "Rating": f"{a.ratings[k]:g}",
             "Weight": pct(a.weights[k], 0) if a.weights[k] else "", "Why not": "" if f.ok else f.reason}
            for k, f in v.values.items()]
    rows.sort(key=lambda r: (r["Weight"] == "", r["Value per share"] == "not available"))
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=35 * (len(rows) + 1) + 3)
    st.caption("Ratings run from 0 (not useful in this phase) to 3 (best fit)." + (" You set these weights." if a.custom_weights else ""))
    _method_chart(a)
    _figures("How each method was calculated", [(NAMES[k], f, None) for k, f in v.values.items() if f.ok])

    st.markdown("**Discounted cash flow**")
    if v.dcf_inputs:
        cols = st.columns(4)
        cols[0].metric("Discount rate", pct(a.rates["wacc"].value))
        cols[1].metric("Growth the price assumes", pct(v.reverse.value), _bound(v.reverse), delta_color="off", delta_arrow="off")
        cols[2].metric("Expected return", pct(v.expected_return.value), _bound(v.expected_return), delta_color="off", delta_arrow="off")
        cols[3].metric("Excess over discount rate", pts(v.excess_return.value))
        grid = pd.DataFrame([[money(x) for _, _, x in row] for row in v.grid],
                            index=[f"Discount {pct(row[0][0])}" for row in v.grid],
                            columns=[f"Terminal {pct(g, 2)}" for _, g, _ in v.grid[0]])
        st.markdown(f"Value per share in {c.currency} as the two main assumptions change:")
        st.dataframe(grid, width="stretch")
        _figures("DCF, reverse DCF and expected return: inputs and sources",
                 [("DCF value", v.values["dcf"], None), ("Growth the price assumes", v.reverse, pct),
                  ("Expected return", v.expected_return, pct), ("Discount rate", a.rates["wacc"], pct)])
    else:
        st.caption(f"Not available: {v.dcf_reason}.")

    st.markdown("**Margin of safety**")
    lines = [f"- {md(n)}: {pct(x, 0) if i == 0 else signed_pct(x)}" for i, (n, x) in enumerate(a.mos.steps)]
    if a.mos.clamped:
        lines.append("- Limited to the allowed range")
    lines.append(f"- **Required: {pct(a.mos.required, 0)}**" + (" (set by you)" if a.mos.overridden else ""))
    st.markdown("\n".join(lines))
    st.caption("Not run yet: " + "; ".join(a.mos.pending) + ".")

    st.markdown("**Fair multiples and peers**")
    st.dataframe(pd.DataFrame([{"Multiple": MULTIPLE_NAMES[k], "Fair value used": f"{f.value:.1f}x", "From": f.describe()}
                               for k, f in v.multiples.items()]), hide_index=True, width="stretch")
    if a.peers:
        st.dataframe(pd.DataFrame([{"Peer": p.symbol, "Name": p.name, "Problem": p.error, "Gross margin": pct(p.gross_margin.value),
                                    **{MULTIPLE_NAMES[k]: f"{f.value:.1f}x" if f.ok else "n.a." for k, f in p.multiples.items()}}
                                   for p in a.peers]), hide_index=True, width="stretch")
    st.caption("Hype check: not run. It arrives in Phase 3.")


def _bound(f):
    return f.estimate if f.estimate.endswith("search limit") else None


def _method_chart(a: Analysis):
    df = pd.DataFrame([{"Method": NAMES[k], "Value": f.value, "Use": "Counts" if a.weights[k] else "Shown only"}
                       for k, f in a.valuation.values.items() if f.ok])
    price = a.company.fact("price").value
    if df.empty or price is None:
        return
    fmt = ",.4f" if 0 < price < 1 else ",.2f"
    bars = alt.Chart(df).mark_bar(cornerRadiusEnd=4, size=16).encode(
        y=alt.Y("Method:N", title=None, sort="-x"),
        x=alt.X("Value:Q", title=f"Value per share, {a.company.currency}. The line marks today's price."),
        color=alt.Color("Use:N", title=None, legend=alt.Legend(orient="top"),
                        scale=alt.Scale(domain=["Counts", "Shown only"], range=[BLUE, "#898781"])),
        tooltip=["Method", "Use", alt.Tooltip("Value:Q", format=fmt)])
    rule = alt.Chart(pd.DataFrame([{"Price": price}])).mark_rule(strokeWidth=2, color=ORANGE).encode(
        x="Price:Q", tooltip=[alt.Tooltip("Price:Q", format=fmt)])
    st.altair_chart((bars + rule).properties(height=28 * len(df) + 60), width="stretch")


def _context(a: Analysis):
    c = a.company
    st.info("News, policy and market context need AI agents, which arrive in Phase 3. Nothing has been searched.")
    _figures("Analyst figures from the data source", [("Median price target", c.fact("analyst_target"), None),
             ("Number of analysts", c.fact("analyst_count"), None), ("Consensus EPS, next fiscal year", c.fact("forward_eps"), None)])


def _qa(a: Analysis):
    st.metric("QA confidence", a.confidence)
    for i in a.gate:
        st.markdown(f"{status(i.status)} **{md(i.check)}** ({i.status}): {md(i.detail)}")
    st.caption("AI agents run: none. AI cost: 0. Claims removed: none.")
    st.markdown("**Every reported figure used**")
    c = a.company
    rows = [{"Figure": k, "Period": "", **_source_row(f)} for k, f in c.facts.items()]
    rows += [{"Figure": k.replace("_", " "), "Period": p, **_source_row(f)} for k, s in c.series.items() for p, f in s.items()]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                 column_config={"Link": st.column_config.LinkColumn(display_text="Open")})
    st.caption("A reference shows that a source reported a figure. It does not show that the source, or the conclusion, is right.")


def _source_row(f) -> dict:
    return {"Value": f"{f.value:,.4g}" if f.ok and abs(f.value) < 1000 else f"{f.value:,.0f}" if f.ok else "not available",
            "Source": f.source or ("calculated" if f.formula else ""), "Field": f.field or f.formula, "Conversion": f.fx,
            "Fetched": f.fetched_at, "Note": f.reason or f.estimate, "Link": f.url or None}
