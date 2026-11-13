"""Analyse page (SPEC §6.14). Fetching runs as a background job; analysis is recomputed on every
override because it is pure and takes milliseconds."""
from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from app.core.methods.catalogue import METHOD_NAMES
from app.core.overrides import Overrides
from app.core.phase import PHASES
from app.core.scoring import AREAS
from app.core.weights import phase_ratings
from app.data import registry
from app.pipeline import Analysis, analyse
from app.services import FetchJobResult, Services, fetch_job, summarise_fetch
from app.ui import fmt

ICON = {"pass": "✅", "warn": "⚠️", "fail": "❌", "na": "➖"}
DISCLAIMER = "Decision aid, not financial or tax advice."
LIMITS = ("References show that a source said something, not that the source or the conclusion is right. "
          "Missing data is shown as \"not available\" and is never filled in.")
CREDIT = ("The lifecycle-phase framework, the 7-step order and the phase-to-valuation-method matrix are adapted "
          "from Brian Feroldi's Stock Simplifier (stocksimplifier.com, \"The 5 Phases of a Company Lifecycle\"). "
          "Thresholds, scoring and all other methods are this tool's own.")


# ---------------------------------------------------------------------- overrides from widget state
def _k(sym: str, name: str) -> str:
    return f"{sym}:{name}"


NUM_OVERRIDES = [  # field, label, scale (display), step, getter on baseline Analysis
    ("rf", "Risk-free rate, 10-year government bond (%)", 100, 0.1, lambda a: a.discount.rf.value),
    ("erp", "Equity risk premium (%)", 100, 0.25, lambda a: a.discount.erp.value),
    ("beta", "Beta", 1, 0.05, lambda a: a.discount.beta.value),
    ("cost_of_debt", "Pre-tax cost of debt (%)", 100, 0.25, lambda a: a.discount.kd.value),
    ("tax_rate", "Tax rate for WACC (%)", 100, 1.0, lambda a: a.discount.tax.value),
    ("terminal_growth", "Terminal growth (%)", 100, 0.25, lambda a: a.discount.terminal_growth.value),
    ("dcf_growth", "DCF early-years growth (%)", 100, 0.5, lambda a: a.dcf_inputs.growth.value),
]


def _differs(v, auto) -> bool:
    return v is not None and auto is not None and abs(v - auto) > 1e-9


def read_overrides(sym: str, peers: list[str], base: Analysis, cfg: dict) -> Overrides:
    ss = st.session_state
    o = Overrides(peers=list(peers))
    ph = ss.get(_k(sym, "phase"), "Auto")
    o.phase = None if ph == "Auto" else int(ph)
    for field, _, scale, _, get in NUM_OVERRIDES:
        v = ss.get(_k(sym, field))
        auto = get(base)
        if v is not None and auto is not None and _differs(v / scale, auto):
            setattr(o, field, v / scale)
    if ss.get(_k(sym, "disc_on")) and ss.get(_k(sym, "disc")) is not None:
        o.discount_rate = ss[_k(sym, "disc")] / 100
    yrs = ss.get(_k(sym, "years"))
    if yrs is not None and yrs != base.dcf_inputs.years:
        o.dcf_years = int(yrs)
    fade = ss.get(_k(sym, "fade"))
    if fade is not None and fade != base.dcf_inputs.fade:
        o.dcf_fade = bool(fade)
    base_mode = ss.get(_k(sym, "fcfbase"), "Auto")
    o.fcf_base = {"Auto": None, "Latest year": "latest", "3-year average": "average3"}[base_mode]
    if ss.get(_k(sym, "mcx_on")) and ss.get(_k(sym, "mcx")) is not None:
        o.maintenance_capex = ss[_k(sym, "mcx")] * 1e6
    pk = ",".join(peers)
    for key in base.fair_multiples.figures:
        v = ss.get(_k(sym, f"{pk}:fm:{key}"))
        if v is not None and _differs(v, base.fair_multiples.figures[key].value):
            o.fair_multiples[key] = v
    if ss.get(_k(sym, "wmode")) == "Custom":
        o.method_weights = {k: float(ss.get(_k(sym, f"w:{k}"), 0)) for k in METHOD_NAMES if k != "reverse_dcf"}
    if ss.get(_k(sym, "aw_on")):
        o.area_weights = {a: float(ss.get(_k(sym, f"aw:{a}"), 25)) for a in AREAS}
    for a in AREAS:
        if ss.get(_k(sym, f"as_on:{a}")) and ss.get(_k(sym, f"as:{a}")) is not None:
            o.area_scores[a] = float(ss[_k(sym, f"as:{a}")])
    mb = ss.get(_k(sym, "minbiz"))
    if mb is not None and _differs(mb, cfg["decision"]["min_business_buy"]):
        o.min_business_buy = float(mb)
    return o


# ---------------------------------------------------------------------- small renderers
def metric(col, label, f, text=None, help_extra=""):
    col.metric(label, text if text is not None else fmt.figure(f),
               help=(fmt.provenance(f) + ("  \n" + help_extra if help_extra else "")) if f is not None else help_extra or None)


def show_workings(f, title="How this was calculated"):
    with st.expander(title):
        st.markdown("\n".join(fmt.workings(f)))


def show_checks(a: Analysis, area: str | None = None):
    rows = [c for c in a.checks if area is None or c.area == area]
    if not rows:
        st.caption("No automatic checks apply here for this phase.")
    for c in rows:
        reason = f" _(not available: {c.reason})_" if c.status == "na" and c.reason else ""
        st.markdown(f"{ICON[c.status]} **{c.name}**: {c.value_text}{reason}  \n"
                    f"<span style='opacity:.75'>{c.why} Thresholds: {c.thresholds}.</span>",
                    unsafe_allow_html=True)


def series_frame(series_map: dict[str, dict], scale: float = 1.0) -> pd.DataFrame:
    rows = []
    for name, s in series_map.items():
        for period, f in s.items():
            if f.ok:
                rows.append({"Year": period[:4], "Series": name, "Value": f.value * scale})
    return pd.DataFrame(rows)


def bar_chart(df: pd.DataFrame, y_title: str):
    if df.empty:
        st.caption("No data to chart.")
        return
    st.altair_chart(alt.Chart(df).mark_bar().encode(
        x=alt.X("Year:N"), xOffset="Series:N", y=alt.Y("Value:Q", title=y_title),
        color="Series:N", tooltip=["Year", "Series", alt.Tooltip("Value:Q", format=",.2f")]), width="stretch")


def line_chart(df: pd.DataFrame, y_title: str):
    if df.empty:
        st.caption("No data to chart.")
        return
    st.altair_chart(alt.Chart(df).mark_line(point=True).encode(
        x="Year:N", y=alt.Y("Value:Q", title=y_title), color="Series:N",
        tooltip=["Year", "Series", alt.Tooltip("Value:Q", format=",.2f")]), width="stretch")


def area_override(sym: str, a: Analysis, area: str):
    s = a.areas[area]
    st.markdown(f"**{area} score**: suggested {fmt.score(s.suggested)} ({s.note})"
                + (f", **your override {fmt.score(s.final)}**" if s.overridden else ""))
    for sub in s.subs:
        st.markdown(f"- {sub.name}: {fmt.score(sub.score)} ({sub.detail})")
    if area in ("Moat", "Management"):
        st.caption("AI rating: not run (the report analyst arrives in Phase 3). Weight renormalises to numbers only.")
    on = st.checkbox(f"Override the {area} score", key=_k(sym, f"as_on:{area}"))
    st.slider(f"{area} score (your value)", 0.0, 5.0, float(round(s.suggested or 2.5, 1)), 0.1,
              key=_k(sym, f"as:{area}"), disabled=not on)


# ---------------------------------------------------------------------- sidebar
def sidebar_inputs(svc: Services):
    with st.sidebar:
        st.header("Stock")
        names = {m.key: m.name for m in registry.MARKETS.values()}
        mk = st.selectbox("Market", list(names), format_func=lambda k: names[k], key="market")
        raw = st.text_input("Ticker or company name",
                            placeholder=f"e.g. {registry.MARKETS[mk].example}", key="raw")
        peers_raw = st.text_input("Peer tickers, comma-separated (optional)", key="peers_raw",
                                  help="Fair multiples default to the peer medians. Without peers, generic defaults "
                                       "are used with a warning.")
        go = st.button("Analyse", type="primary", disabled=not raw.strip())
        st.caption("Full Yahoo symbols (BHP.AX, 7203.T, SHEL.L) work from any market.")
    if go:
        peers = [p.strip() for p in peers_raw.split(",") if p.strip()]
        st.session_state["job_id"] = svc.jobs.submit("fetch", fetch_job(svc, raw, mk, peers), summarise_fetch)
        st.session_state.pop("result", None)


def assumptions_sidebar(sym: str, base: Analysis, a: Analysis, cfg: dict):
    with st.sidebar:
        st.divider()
        st.header("Overrides")
        st.caption("Every automatic value can be changed. Changes are kept for this session; saving arrives "
                   "in Phase 2.")
        auto = base.phase.detected
        opts = ["Auto"] + [str(n) for n in PHASES]
        st.selectbox("Lifecycle phase", opts, key=_k(sym, "phase"),
                     format_func=lambda x: (f"Auto: {PHASES[auto]['name']}" if auto else "Auto: unknown")
                     if x == "Auto" else f"{x}. {PHASES[int(x)]['name']}")
        with st.expander("Discount rate and DCF"):
            for field, label, scale, step, get in NUM_OVERRIDES:
                v = get(base)
                if v is None:
                    continue
                st.number_input(label, value=float(round(v * scale, 4)), step=float(step), key=_k(sym, field))
            st.caption(f"WACC {fmt.pct(a.discount.wacc.value, 2)}; cost of equity {fmt.pct(a.discount.ke.value, 2)}. "
                       "Check the current 10-year government bond yield for this market.")
            on = st.checkbox("Set the discount rate myself", key=_k(sym, "disc_on"))
            st.number_input("Discount rate (%)", value=float(round((base.discount.wacc.value or 0.08) * 100, 2)),
                            step=0.25, key=_k(sym, "disc"), disabled=not on)
            st.slider("Forecast years", 5, 15, int(base.dcf_inputs.years), key=_k(sym, "years"))
            st.checkbox("Fade growth to terminal", value=bool(base.dcf_inputs.fade), key=_k(sym, "fade"))
            st.radio("Starting free cash flow", ["Auto", "Latest year", "3-year average"], horizontal=True,
                     key=_k(sym, "fcfbase"))
            on = st.checkbox("Override maintenance capex (owner earnings)", key=_k(sym, "mcx_on"))
            da = a.metrics["depreciation"].value
            st.number_input(f"Maintenance capex ({a.company.currency} millions)",
                            value=float(round((da or 0) / 1e6, 1)), key=_k(sym, "mcx"), disabled=not on)
        with st.expander("Fair multiples"):
            pk = ",".join(base.overrides.peers)
            for key, f in base.fair_multiples.figures.items():
                src = base.fair_multiples.source[key]
                st.number_input(f"{f.label} ({src})", value=float(round(f.value, 2)), step=0.5,
                                key=_k(sym, f"{pk}:fm:{key}"))
        with st.expander("Valuation method weights"):
            mode = st.radio("Weights", ["Set by phase", "Custom"], horizontal=True, key=_k(sym, "wmode"))
            for k in METHOD_NAMES:
                if k == "reverse_dcf" or (k == "roe_pb" and not a.sector.financial):
                    continue
                st.slider(METHOD_NAMES[k], 0, 100, int(round(base.method_weights.weight(k))), key=_k(sym, f"w:{k}"),
                          disabled=mode != "Custom")
        with st.expander("Area weights"):
            on = st.checkbox("Override area weights", key=_k(sym, "aw_on"))
            defaults = (base.area_weights.final if base.area_weights else {x: 25.0 for x in AREAS})
            for ar in AREAS:
                st.slider(ar, 0, 100, int(round(defaults[ar])), key=_k(sym, f"aw:{ar}"), disabled=not on)
        st.number_input("Minimum business score for Buy", 0.0, 5.0, float(cfg["decision"]["min_business_buy"]), 0.1,
                        key=_k(sym, "minbiz"))


# ---------------------------------------------------------------------- page
def render(svc: Services):
    st.title("Analyse a stock")
    st.caption(f"{DISCLAIMER} {LIMITS}")
    sidebar_inputs(svc)

    job_id = st.session_state.get("job_id")
    if job_id and "result" not in st.session_state:
        poll(svc, job_id)
        return
    res: FetchJobResult | None = st.session_state.get("result")
    if res is None:
        st.info("Choose a market, enter a ticker or company name in the sidebar, then press Analyse.")
        st.caption(CREDIT)
        return
    if res.fetched is None:
        st.error(res.resolution.message or "Could not resolve that ticker.")
        if res.resolution.candidates:
            st.markdown("Candidates: " + ", ".join(fmt.plain(f"{c['symbol']} ({c.get('name', '')})")
                                                    for c in res.resolution.candidates))
        return

    fetched = res.fetched
    sym = fetched.company.symbol
    peers = [p.symbol for p in fetched.peers]
    base = analyse(fetched, Overrides(peers=peers), svc.cfg)
    o = read_overrides(sym, peers, base, svc.cfg)
    a = analyse(fetched, o, svc.cfg)
    if res.resolution.how == "name search":
        st.info(f"'{st.session_state.get('raw')}' resolved to **{sym}** by name search. Check it is the company "
                "you meant.")
    assumptions_sidebar(sym, base, a, svc.cfg)
    header(a)
    tabs = st.tabs(["1. Business", "2. Phase", "3. Moat", "4. Management", "5. Growth & profits", "6. Risks",
                    "7. Valuation", "8. Context", "9. QA & sources"])
    with tabs[0]:
        tab_business(a)
    with tabs[1]:
        tab_phase(a, svc.cfg)
    with tabs[2]:
        tab_moat(sym, a)
    with tabs[3]:
        tab_management(sym, a)
    with tabs[4]:
        tab_growth(sym, a)
    with tabs[5]:
        tab_risks(sym, a)
    with tabs[6]:
        tab_valuation(a)
    with tabs[7]:
        st.info("Context analysis (company announcements, analyst moves, market, policy and global news) needs the "
                "news and policy agents, which arrive in Phase 3. Nothing is shown rather than anything unverified.")
    with tabs[8]:
        tab_qa(a)
    st.caption(CREDIT)


def poll(svc: Services, job_id: str):
    @st.fragment(run_every=0.75)
    def _poll():
        s = svc.jobs.status(job_id)
        if s is None:
            st.error("Job not found.")
            return
        if s.status in ("queued", "running"):
            st.progress(min(max(s.progress, 0.0), 1.0), text=s.message or s.status)
            return
        if s.status == "failed":
            st.error(f"Fetching failed: {s.error}")
            st.caption("Check the ticker and market. If every ticker fails, Yahoo may have changed: run "
                       "`pip install -U yfinance` and restart.")
            st.session_state.pop("job_id", None)
            return
        st.session_state["result"] = svc.jobs.result(job_id)
        st.rerun()
    _poll()


def header(a: Analysis):
    co = a.company
    st.subheader(fmt.plain(f"{co.name} ({co.symbol})"))
    st.caption(fmt.plain(", ".join(x for x in (co.sector, co.industry, a.market.name, f"prices in {co.currency}")
                                   if x))
               + " · Not saved (saving arrives in Phase 2)")
    if a.gate1.blocked:
        st.error("**Blocked.** " + " ".join(a.gate1.block_reasons))
    c = st.columns(5)
    metric(c[0], "Price", co.price, help_extra=f"As of {co.price.prov.as_of}")
    c[1].metric("Phase", f"{a.phase.phase} of 5" if a.phase.phase else "Unknown",
                (f"{a.phase.name} · " if a.phase.phase else "") + f"confidence {a.phase.confidence}"
                + (" · overridden" if a.phase.overridden else ""), delta_color="off")
    metric(c[2], "Business score", a.business.value, fmt.score(a.business.value.value))
    metric(c[3], "Valuation score", a.call.score, fmt.score(a.call.score.value))
    c[4].metric("Decision", a.decision.decision + (" · Low confidence" if a.decision.low_confidence else ""))
    c = st.columns(5)
    metric(c[0], "Fair value", a.fair_value)
    metric(c[1], "Gap to fair value", a.call.gap, fmt.pct(a.call.gap.value, signed=True))
    c[2].metric("Required margin of safety", fmt.pct(a.mos.value, 0), a.call.label, delta_color="off")
    metric(c[3], f"Expected return ({a.expected_return.basis})", a.expected_return.value)
    c[4].metric("QA confidence", a.qa_confidence)
    box = {"Buy": st.success, "Watch": st.info, "Pass": st.error, "Blocked": st.error}[a.decision.decision]
    box(f"**{a.decision.decision}.** {a.decision.reason}  \n" + "  \n".join(f"- {r}" for r in a.decision.reasons))
    if a.decision.fragile:
        st.warning(f"**Fragile.** {a.decision.fragile_detail}")
    for n in a.notes:
        st.warning(n)
    stale = [i for i in a.gate1.issues if i.code == "stale"]
    if stale:
        st.warning("**Stale data.** " + " ".join(i.message for i in stale))
    if co.fin_currency != co.currency and co.fx.ok:
        st.caption(f"Financials reported in {co.fin_currency}, converted at {co.fx.value:.4f} {co.fin_currency}/"
                   f"{co.currency} ({co.fx.prov.fetched_at}).")


def tab_business(a: Analysis):
    st.text_input("How does it make money? One sentence: what it sells, to whom, and how it gets paid.",
                  key=_k(a.symbol, "sentence"))
    if a.company.summary:
        with st.expander("Company description (Yahoo)"):
            st.markdown(fmt.plain(a.company.summary))
    df = series_frame({"Revenue": a.company.s("revenue"), "Operating income": a.company.s("operating_income")}, 1e-6)
    bar_chart(df, f"{a.company.currency} millions")


def tab_phase(a: Analysis, cfg: dict):
    ph = a.phase
    if ph.phase:
        st.markdown(f"#### Phase {ph.phase} of 5: {ph.name}")
    st.write(("You set this phase manually. The automatic test said: " if ph.overridden else "") + ph.reason)
    if ph.confidence == "low":
        st.warning("Low confidence: " + "; ".join(ph.near) + ". Please confirm the phase.")
    st.markdown("**The three signals**")
    for s in ph.signals:
        icon = "➖" if s.answer is None else "✅" if s.answer else "❌"
        st.markdown(f"{icon} **{s.question}** {s.detail}", help=fmt.provenance(s.figure) if s.figure else None)
    cols = st.columns(5)
    for n, p in PHASES.items():
        cols[n - 1].markdown(f"**▶ {n}. {p['name']}**" if n == ph.phase else
                             f"<span style='opacity:.5'>{n}. {p['name']}</span>", unsafe_allow_html=True)
    if ph.phase:
        info = PHASES[ph.phase]
        c = st.columns(3)
        c[0].markdown(f"**Value comes from**  \n{info['value_from']}")
        c[1].markdown(f"**Key metric**  \n{info['key_metric']}")
        c[2].markdown(f"**Judge management**  \n{info['judge_mgmt'].capitalize()}")
        ratings = phase_ratings(ph.phase, a.sector, cfg)
        rows = [{"Method": METHOD_NAMES[k], "Rating (0-3)": "check only" if r is None else str(r), "Note": n}
                for k, (r, n) in ratings.items() if r != 0 and k in METHOD_NAMES]
        st.markdown("**Valuation methods used in this phase**")
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption(f"Rule applied: {ph.rule}. {CREDIT}")


def tab_moat(sym, a: Analysis):
    st.markdown("**Why can't a well-funded competitor take these customers?**")
    show_checks(a, "Moat")
    line_chart(series_frame({"Gross margin": a.metrics.series["gross_margin"]}, 100), "Gross margin (%)")
    area_override(sym, a, "Moat")


def tab_management(sym, a: Analysis):
    show_checks(a, "Management")
    c = st.columns(3)
    metric(c[0], "Insider ownership", a.company.insider_pct)
    metric(c[1], "Capital returned (% of OCF)", a.metrics["capital_return_ratio"])
    metric(c[2], "Stock-based pay (% of revenue)", a.metrics["sbc_pct_rev"])
    line_chart(series_frame({"Shares": a.company.s("shares")}, 1e-6), "Shares (millions)")
    if a.phase.phase:
        st.markdown(f"**For this phase, judge management {PHASES[a.phase.phase]['judge_mgmt']}.**")
    area_override(sym, a, "Management")


def tab_growth(sym, a: Analysis):
    show_checks(a, "Growth & profits")
    line_chart(series_frame({"Gross": a.metrics.series["gross_margin"], "Operating": a.metrics.series["op_margin"],
                             "FCF": a.metrics.series["fcf_margin"]}, 100), "Margin (%)")
    ds = a.dividend_safety
    if ds is None:
        st.caption("Dividend Safety: not a dividend payer.")
    else:
        st.markdown(f"**Dividend Safety score: {ds.score} of 5** ({ds.available} criteria had data)")
        for name, ok, detail in ds.items:
            st.markdown(f"{'➖' if ok is None else '✅' if ok else '❌'} {name}: {detail}")
    area_override(sym, a, "Growth & profits")
    st.divider()
    show_checks(a, "Balance sheet")
    area_override(sym, a, "Balance sheet")


def tab_risks(sym, a: Analysis):
    weak = sorted([c for c in a.checks if c.status in ("warn", "fail")], key=lambda c: c.status != "fail")
    st.markdown("**Weak checks**")
    if weak:
        for c in weak:
            st.markdown(f"{ICON[c.status]} **{c.area}: {c.name}**: {c.value_text}")
    else:
        st.write("None of the automatic checks raised a concern.")
    st.markdown("**Report red flags**")
    st.caption("Not run: auditor changes, impairments, customer concentration and related-party items are detected "
               "by the report analyst (Phase 3).")
    st.text_area("Your thesis: why you would own it", key=_k(sym, "thesis"))
    st.text_area("Thesis-breakers: short phrases, one per line (used by alerts from Phase 2)", key=_k(sym, "breakers"))


def tab_valuation(a: Analysis):
    co, ccy = a.company, a.company.currency
    rows = []
    for k, r in a.methods.items():
        if k == "roe_pb" and not a.sector.financial:
            continue
        mw = a.method_weights.rows.get(k)
        rows.append({"Method": r.name,
                     "Value per share": fmt.money(r.value.value, ccy) if r.value.ok and k != "reverse_dcf"
                     else fmt.pct(r.value.value) if r.value.ok else fmt.NA,
                     "Rating": "check only" if k == "reverse_dcf" else str(
                         mw.rating if mw and mw.rating is not None else
                         "custom" if a.method_weights.mode == "custom" else 0),
                     "Weight": f"{a.method_weights.weight(k):.0f}%",
                     "Fair multiple": fmt.figure(r.fair_multiple) if r.fair_multiple else "",
                     "Status / reason": "ok" if r.has_value else (r.value.reason or r.status),
                     "Note": " ".join(x for x in (r.note, mw.note if mw else "", r.value.estimate and f"estimate: {r.value.estimate}" or "") if x)})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    if a.method_weights.note:
        st.caption(a.method_weights.note)
    chart = [{"Method": a.methods[k].name, "Value": a.methods[k].value.value} for k in a.methods
             if a.method_weights.weight(k) > 0 and a.methods[k].has_value]
    if a.fair_value.ok:
        chart.append({"Method": "Fair value (blend)", "Value": a.fair_value.value})
    if chart and co.price.ok:
        df = pd.DataFrame(chart)
        bars = alt.Chart(df).mark_bar().encode(
            x=alt.X("Value:Q", title=f"Value per share ({ccy})"), y=alt.Y("Method:N", sort=None, title=None),
            tooltip=["Method", alt.Tooltip("Value:Q", format=",.2f")])
        rule = alt.Chart(pd.DataFrame({"Price": [co.price.value]})).mark_rule(strokeDash=[5, 4], size=2).encode(
            x="Price:Q")
        st.altair_chart(bars + rule, width="stretch")
        st.caption("Weighted methods only. The dashed line is today's price.")
    if a.fair_value.ok:
        show_workings(a.fair_value, "Fair value workings")

    st.markdown("**Margin of safety**")
    mrows = [{"Factor": f.name, "Change": f"{f.delta * 100:+.0f} pts" if f.applied else "—",
              "Applies": "yes" if f.applied else "no", "Detail": f.detail} for f in a.mos.factors]
    st.dataframe(pd.DataFrame(mrows), hide_index=True, width="stretch")
    st.caption(f"Base 15%, clamped to 10–40%: raw {a.mos.raw:.0%} → required {a.mos.value:.0%}. "
               "Sentiment only ever raises the bar.")

    with st.expander("DCF detail and sensitivity", expanded=False):
        d = a.methods["dcf"]
        di = a.dcf_inputs
        st.markdown("\n".join(fmt.workings(di.fcf0) + fmt.workings(di.growth) + fmt.workings(di.discount, max_depth=1)
                              + fmt.workings(di.terminal_growth) + fmt.workings(di.net_debt, max_depth=1)))
        if not d.has_value:
            st.write(f"DCF not available: {d.value.reason}")
        else:
            w = d.details["workings"]
            if a.method_weights.weight("dcf") == 0:
                st.info("The DCF is not weighted for this phase; shown for reference.")
            st.dataframe(pd.DataFrame({"Year": range(1, len(w["flows"]) + 1),
                                       "Growth": [fmt.pct(g) for g in w["growth_rates"]],
                                       "FCF": [fmt.big(f, ccy) for f in w["flows"]],
                                       "Present value": [fmt.big(p, ccy) for p in w["pv_flows"]]}),
                         hide_index=True, width="stretch")
            st.caption(f"Terminal value share of EV: {fmt.pct(w['terminal_share'], 0)}.")
            grid = pd.DataFrame(d.details["grid"]).T
            grid.index = [f"Discount {fmt.pct(r)}" for r in grid.index]
            grid.columns = [f"Terminal {fmt.pct(g)}" for g in grid.columns]
            st.dataframe(grid.style.format("{:,.2f}", na_rep="—"), width="stretch")
            st.caption(a.decision.fragile_detail)

    rev = a.methods["reverse_dcf"]
    st.markdown("**What the price implies (reverse DCF)**")
    if rev.value.ok:
        st.write(f"Growth the price assumes: **{fmt.pct(rev.value.value)}** a year at first. {rev.note}")
    else:
        st.write(f"Not available: {rev.value.reason}")
    er = a.expected_return
    st.markdown(f"**Expected return** ({er.basis}): {fmt.figure(er.value)} vs WACC {fmt.pct(a.discount.wacc.value)}; "
                f"excess {fmt.figure(er.excess)}.")
    if not er.value.ok:
        st.caption(er.value.reason)
    st.markdown("**Hype check**")
    if a.hype.triggered:
        st.warning("Hype triggers fired (the hype tests need the hype agent, Phase 3; MoS raised 5 pts):  \n"
                   + "  \n".join(f"- {r}" for r in a.hype.reasons))
    else:
        st.caption("No hype trigger fired. Checked: " + "; ".join(a.hype.checked or ["nothing (data missing)"]))

    with st.expander("Multiples and peers"):
        fm = a.fair_multiples
        st.dataframe(pd.DataFrame([{"Multiple": f.label, "Value": fmt.figure(f), "Source": fm.source[k],
                                    "Detail": f.prov.formula or f.prov.note or ""} for k, f in fm.figures.items()]),
                     hide_index=True, width="stretch")
        if a.peers:
            st.dataframe(pd.DataFrame([{"Ticker": p.symbol, "Name": p.name, "Found": p.ok,
                                        **{k: (round(f.value, 2) if f.ok else None) for k, f in p.multiples.items()},
                                        "Gross margin": fmt.figure(p.gross_margin) if p.gross_margin else fmt.NA}
                                       for p in a.peers]), hide_index=True, width="stretch")
        else:
            st.caption("No peers. Add peer tickers in the sidebar.")


def tab_qa(a: Analysis):
    g = a.gate1
    st.markdown(f"**{g.gate}: {g.outcome}**")
    for i in g.issues:
        st.markdown(f"{'⛔' if i.outcome == 'block' else '⚠️'} {i.message}")
    for p in g.passed:
        st.markdown(f"✅ {p}")
    st.markdown("**Agent output gate**: no agents run (numbers-only mode). Removed claims: none.")
    r = a.recon
    st.markdown("**Two-source reconciliation**")
    if r is None or r.status != "done":
        st.caption(r.reason if r else "not run")
    else:
        st.caption(f"Tolerance {r.tolerance:.0%}. Mismatch rate: {fmt.pct(r.mismatch_rate, 0)} "
                   f"of {len(r.compared)} compared values. EDGAR wins on mismatch. Source: {r.url}")
        st.dataframe(pd.DataFrame([{"Concept": i.concept, "Period": i.period, "Yahoo": i.yahoo, "EDGAR": i.edgar,
                                    "Difference": fmt.pct(i.diff), "Status": i.status, "EDGAR tag": i.edgar_tag}
                                   for i in r.items]), hide_index=True, width="stretch")
    st.markdown("**Sources**")
    st.dataframe(pd.DataFrame([{"Source": s.name, "OK": s.ok, "Fetched": s.fetched_at, "From cache": s.from_cache,
                                "Stale": s.stale, "Error": s.error, "URL": s.url} for s in a.company.sources]),
                 hide_index=True, width="stretch")
    st.markdown("**Provenance of every figure**")
    rows = []
    for f in a.provenance():
        p = f.prov
        rows.append({"Figure": f.label, "Value": fmt.figure(f), "Source": p.source, "Field / formula": p.formula or p.field,
                     "Period": p.period, "As of": p.as_of, "Fetched": p.fetched_at, "FX": p.fx, "URL": p.url,
                     "Estimate": f.estimate, "Not available because": None if f.ok else f.reason})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption(f"Agents run: none. AI cost: $0.00. Mode: {a.mode}. Fetch {a.fetch_seconds:.1f} s, compute "
               f"{a.compute_seconds * 1000:.0f} ms. App {a.app_version}, logic {a.logic_version}. Run {a.run_id}.")
    st.caption(LIMITS)
