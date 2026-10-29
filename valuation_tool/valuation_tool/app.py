"""Stock analyser: lifecycle phase, quality checks, valuation, then Buy / Watch / Pass.

Run with:  streamlit run app.py
"""
import datetime as dt
import json
import math
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

import analysis as A
import data as D
import valuation as V

st.set_page_config(page_title="Stock Analyser", page_icon="📊", layout="wide")
SAVE_FILE = Path(__file__).with_name("my_analyses.json")
ICON = {"pass": "✅", "warn": "⚠️", "fail": "❌", "na": "➖"}
METHODS = ["DCF", "P/E", "EV/EBITDA", "P/S", "P/GP", "P/B", "Graham"]


# ---------------------------------------------------------------- helpers
@st.cache_data(ttl=3600, show_spinner=False)
def load_company(symbol):
    return D.fetch_company(symbol)


@st.cache_data(ttl=3600, show_spinner=False)
def load_peers(symbols):
    return D.fetch_peer_multiples(list(symbols))


def missing(x):
    return x is None or (isinstance(x, float) and math.isnan(x))


def pct(x, d=1):
    return "—" if missing(x) else f"{x * 100:.{d}f}%"


def money(x, ccy="", d=2):
    return "—" if missing(x) else f"{x:,.{d}f} {ccy}".strip()


def big(x, ccy=""):
    if missing(x):
        return "—"
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if abs(x) >= size:
            return f"{x / size:,.2f}{unit} {ccy}".strip()
    return f"{x:,.0f} {ccy}".strip()


def score_txt(x):
    return "—" if missing(x) else f"{x:.1f} / 5"


def number_box(label, value, step, key, help=None):
    return st.number_input(label, value=float(value), step=float(step), key=key, help=help)


def yearly_frame(series: dict, scale_to_billions=True) -> tuple[pd.DataFrame, str]:
    """{name: {year: value}} -> DataFrame indexed by year, oldest first."""
    years = sorted({y for d in series.values() for y in d if y != "TTM"})
    df = pd.DataFrame({name: [d.get(y) for y in years] for name, d in series.items()}, index=years)
    unit = ""
    if scale_to_billions:
        peak = df.abs().max().max()
        for size, u in ((1e9, "billions"), (1e6, "millions")):
            if peak and peak >= size:
                df, unit = df / size, u
                break
    return df, unit


def show_checks(checks, area=None):
    rows = [c for c in checks if area is None or c["area"] == area]
    if not rows:
        st.caption("No automatic checks apply here for this phase.")
    for c in rows:
        st.markdown(f"{ICON[c['status']]} **{c['name']}**: {c['value']}  \n"
                    f"<span style='opacity:.7'>{c['why']}</span>", unsafe_allow_html=True)


def load_saved():
    try:
        return json.loads(SAVE_FILE.read_text())
    except Exception:
        return {}


def write_saved(saved):
    SAVE_FILE.write_text(json.dumps(saved, indent=2))


# ---------------------------------------------------------------- my list page
with st.sidebar:
    page = st.radio("View", ["Analyse a stock", "My list"], horizontal=True, label_visibility="collapsed")

if page == "My list":
    st.title("My list")
    saved = load_saved()
    if not saved:
        st.info("No saved analyses yet. Analyse a stock, then press Save analysis.")
        st.stop()
    order = {"Buy": 0, "Watch": 1, "Pass": 2}
    rows = sorted(saved.values(), key=lambda r: (order.get(r["decision"], 3), r["symbol"]))
    st.dataframe(pd.DataFrame([{
        "Decision": r["decision"], "Ticker": r["symbol"], "Name": r["name"], "Phase": r["phase"],
        "Business": score_txt(r["business"]), "Valuation": score_txt(r["valuation"]),
        "Price then": money(r["price"], r["currency"]), "Fair value": money(r["fair"], r["currency"]),
        "Saved": r["saved"],
    } for r in rows]), hide_index=True, width="stretch")
    for r in rows:
        if r.get("thesis") or r.get("risks"):
            with st.expander(f"{r['symbol']}: thesis and risks"):
                if r.get("thesis"):
                    st.markdown(f"**Thesis.** {r['thesis']}")
                if r.get("risks"):
                    st.markdown(f"**What would break it.** {r['risks']}")
    drop = st.selectbox("Remove an analysis", ["None"] + sorted(saved))
    if drop != "None" and st.button(f"Remove {drop}"):
        saved.pop(drop)
        write_saved(saved)
        st.rerun()
    st.caption(f"Saved in {SAVE_FILE.name} next to app.py. Prices are as of each save date; "
               "re-run an analysis to refresh it.")
    st.stop()

# ---------------------------------------------------------------- choose a stock
st.title("Stock Analyser")
st.caption("Places a company in its lifecycle phase, judges its quality and value by that phase's standards, "
           "and ends with Buy, Watch or Pass. The phase framework is adapted from Brian Feroldi's Stock Simplifier. "
           "A decision aid, not financial advice.")

with st.sidebar:
    st.header("Stock")
    market = st.selectbox("Market", list(D.EXCHANGES))
    suffix = D.EXCHANGES[market]
    raw = st.text_input("Ticker", placeholder=f"e.g. {D.EXAMPLES.get(suffix, 'AAPL')}")
    st.caption("You can also type a full Yahoo symbol, like BHP.AX, 7203.T or RELIANCE.NS.")

if not raw.strip():
    st.info("Choose a market and enter a ticker in the sidebar to start.")
    st.stop()

symbol = D.to_symbol(raw, suffix)
try:
    with st.spinner(f"Fetching {symbol}…"):
        co = load_company(symbol)
except Exception as e:
    st.error(f"Couldn't load {symbol}: {e}")
    st.caption("Check the ticker and the market. If every ticker fails, Yahoo may have changed "
               "its site: run `pip install -U yfinance` and restart.")
    st.stop()

ccy, price, shares = co["currency"], co["price"], co["shares"]
defaults = D.MARKET_DEFAULTS.get(D.suffix_of(symbol), D.MARKET_DEFAULTS[""])
k = symbol + ":"  # per-stock widget keys, so assumptions reset when the stock changes
m = A.compute_metrics(co)
ph = A.detect_phase(m)
ss = st.session_state

# ---------------------------------------------------------------- sidebar assumptions
with st.sidebar:
    st.header("Phase")
    detected = ph["phase"]
    auto_label = f"Auto: {A.PHASES[detected]['name']}" if detected else "Auto: not enough data"
    phase_opts = [auto_label] + [f"{n}. {p['name']}" for n, p in A.PHASES.items()]
    choice = st.selectbox("Lifecycle phase", phase_opts, key=k + "phase")
    phase = detected if choice == auto_label else int(choice.split(".")[0])
    overridden = choice != auto_label
    pinfo = A.PHASES.get(phase or 4)

    st.header("Discount rate")
    rf = number_box("Risk-free rate, 10-year govt bond (%)", defaults["rf"] * 100, 0.1, k + "rf",
                    help="Defaults are approximate. Check today's yield for this market.") / 100
    erp = number_box("Equity risk premium (%)", defaults["erp"] * 100, 0.25, k + "erp") / 100
    beta = number_box("Beta", round(co["beta"] or 1.0, 2), 0.05, k + "beta")
    kd = number_box("Pre-tax cost of debt (%)", (defaults["rf"] + 0.02) * 100, 0.25, k + "kd") / 100
    tax = number_box("Tax rate (%)", defaults["tax"] * 100, 1, k + "tax") / 100
    ke = V.capm(rf, beta, erp)
    disc = V.wacc(ke, kd, tax, co["market_cap"], co["debt"])
    st.caption(f"Cost of equity {pct(ke, 2)}. WACC {pct(disc, 2)}.")
    if st.checkbox("Set the discount rate myself", key=k + "ovr"):
        disc = number_box("Discount rate (%)", round(disc * 100, 2), 0.25, k + "disc") / 100

    st.header("Cash-flow forecast")
    fcf_hist = co["fcf"]
    base_mode = st.radio("Starting free cash flow", ["Latest year", "3-year average"],
                         horizontal=True, key=k + "base")
    hist_g = V.cagr(fcf_hist)
    default_g = min(max(hist_g if hist_g is not None else 0.06, 0.0), 0.15)
    growth = number_box("Growth in the early years (%)", round(default_g * 100, 1), 0.5, k + "g") / 100
    st.caption(f"Past free-cash-flow growth: {pct(hist_g)} a year.")
    years = st.slider("Forecast years", 5, 15, 10, key=k + "yrs")
    tg = number_box("Long-run growth after that (%)", defaults["tg"] * 100, 0.25, k + "tg") / 100
    fade = st.checkbox("Slow growth down gradually to the long-run rate", value=True, key=k + "fade")

    st.header("Multiples")
    peers_raw = st.text_input("Peer tickers, comma-separated", key=k + "peers",
                              help="Same market as above, or full Yahoo symbols for other markets.")
    peer_syms = tuple(D.to_symbol(p, suffix) for p in peers_raw.split(",") if p.strip())
    peers = []
    if peer_syms:
        with st.spinner("Fetching peers…"):
            peers = load_peers(peer_syms)
    med = {
        "pe": V.clean_median([p["pe"] for p in peers], 150),
        "pb": V.clean_median([p["pb"] for p in peers], 50),
        "ev": V.clean_median([p["ev_ebitda"] for p in peers], 80),
        "ps": V.clean_median([p["ps"] for p in peers], 60),
        "pgp": V.clean_median([p["pgp"] for p in peers], 120),
    }
    pk = k + ",".join(peer_syms) + ":"
    t_pe = number_box("Fair P/E", round(med["pe"] or 15.0, 1), 0.5, pk + "pe")
    t_ev = number_box("Fair EV/EBITDA", round(med["ev"] or 10.0, 1), 0.5, pk + "ev")
    t_ps = number_box("Fair price / sales", round(med["ps"] or 3.0, 2), 0.25, pk + "ps")
    t_pgp = number_box("Fair price / gross profit", round(med["pgp"] or 6.0, 2), 0.5, pk + "pgp")
    t_pb = number_box("Fair P/B", round(med["pb"] or 2.0, 2), 0.1, pk + "pb")
    st.caption("These start at the peer median when you add peers, otherwise at broad market levels.")

    st.header("Valuation weights")
    weight_mode = st.radio("Weights", ["Set by phase", "Custom"], horizontal=True, key=k + "wmode")
    if weight_mode == "Custom":
        wk = f"{k}{phase}:"
        weights = {meth: st.slider(meth, 0, 100, pinfo["weights"].get(meth, 0), key=wk + meth) for meth in METHODS}
    else:
        weights = dict(pinfo["weights"])
        st.caption(", ".join(f"{meth} {w}%" for meth, w in weights.items()))
    thr = st.slider("Gap needed to call it under or over (%)", 5, 40, 15) / 100

# ---------------------------------------------------------------- calculations
net_debt = (co["debt"] or 0) - (co["cash"] or 0)
fcf0 = None
if fcf_hist:
    window = fcf_hist[:1] if base_mode == "Latest year" else fcf_hist[:3]
    fcf0 = sum(window) / len(window)

notes = []
if co["sector"] in ("Financial Services", "Real Estate"):
    notes.append("Banks, insurers and REITs don't fit revenue, margin or free-cash-flow tests well, "
                 "so the phase and checks may mislead. Lean on P/B and dividend or NAV methods.")
if ph["confidence"] == "low" and not overridden:
    notes.append("This company sits near a phase boundary. Check the Phase tab and override it in the "
                 "sidebar if it looks wrong.")
if phase in (1, 2) and not peers:
    notes.append("Sales multiples vary hugely by industry. Add peers in the sidebar so the fair "
                 "price/sales and price/gross profit mean something.")

dcf_res = None
if not shares:
    notes.append("Share count is missing, so per-share values can't be calculated.")
elif fcf0 is not None and fcf0 > 0 and disc > tg:
    dcf_res = V.dcf(fcf0, growth, years, tg, disc, net_debt, shares, fade)
    if weights.get("DCF") and dcf_res["terminal_share"] > 0.75:
        notes.append(f"{pct(dcf_res['terminal_share'], 0)} of the DCF value comes from years after the "
                     "forecast, so it leans heavily on long-run assumptions.")
elif disc <= tg:
    notes.append("The discount rate must be higher than long-run growth for the DCF to work.")

mult = V.multiple_values(co["eps"], co["bvps"], co["ebitda"], net_debt, shares, t_pe, t_pb, t_ev,
                         co["revenue"], co["gross_profit"], t_ps, t_pgp)
values = {"DCF": dcf_res["per_share"] if dcf_res else None, **mult,
          "Graham": V.graham_number(co["eps"], co["bvps"])}
fair = V.blend({meth: (values[meth], weights.get(meth, 0)) for meth in METHODS})
label, upside = V.verdict(fair, price, thr)
if fair is None and any(weights.values()):
    notes.append("None of the weighted methods could produce a value. Try custom weights, "
                 "or override the phase.")

checks = A.run_checks(m, phase, disc)
auto_q = A.quality_score(checks)
moat_score = ss.get(k + "moat", 2.5) if ss.get(k + "moat_on") else None
mgmt_score = ss.get(k + "mgmt", 2.5) if ss.get(k + "mgmt_on") else None
biz = A.business_score(auto_q, moat_score, mgmt_score)
val_s = A.valuation_score(upside)
dec, dec_why = A.decision(biz, label, phase)

# ---------------------------------------------------------------- headline
st.subheader(f"{co['name']} ({symbol})")
st.caption(", ".join([x for x in (co["sector"], co["industry"]) if x] + [f"prices in {ccy}"]))

c1, c2, c3, c4 = st.columns(4)
c1.metric("Phase", f"{phase} of 5" if phase else "—", pinfo["name"] if phase else None, delta_color="off")
c2.metric("Business", score_txt(biz))
c3.metric("Valuation", score_txt(val_s))
c4.metric("Decision", dec)
c5, c6, c7, c8 = st.columns(4)
c5.metric("Price", money(price, ccy))
c6.metric("Fair value", money(fair, ccy))
c7.metric("Gap to fair value", pct(upside))
c8.metric("Valuation call", label)

{"Buy": st.success, "Watch": st.info, "Pass": st.error}[dec](f"**{dec}.** {dec_why}")
for n in notes:
    st.warning(n)

if st.button("Save analysis"):
    saved = load_saved()
    saved[symbol] = {
        "symbol": symbol, "name": co["name"], "currency": ccy,
        "phase": f"{phase}. {pinfo['name']}" if phase else "—",
        "business": biz, "valuation": val_s, "verdict": label, "decision": dec,
        "price": price, "fair": fair, "saved": dt.date.today().isoformat(),
        "sentence": ss.get(k + "sentence", ""), "thesis": ss.get(k + "thesis", ""),
        "risks": ss.get(k + "risks", ""),
    }
    write_saved(saved)
    st.toast(f"Saved {symbol} to My list.")

if co["fx_rate"] != 1:
    st.caption(f"Financials are reported in {co['fin_currency']} and converted at "
               f"{co['fx_rate']:.4f} {co['fin_currency']}/{ccy}.")

# ---------------------------------------------------------------- the seven steps
tabs = st.tabs(["1. Business", "2. Phase", "3. Moat", "4. Management",
                "5. Growth & profits", "6. Risks", "7. Valuation", "Data"])
fin = co["fin"]

with tabs[0]:
    st.text_input("How does it make money? One sentence: what it sells, to whom, and how it gets paid.",
                  key=k + "sentence")
    st.caption("If you can't explain the business simply, no amount of financial analysis will rescue the decision.")
    if co["summary"]:
        with st.expander("Company description from Yahoo"):
            st.write(co["summary"])
    df, unit = yearly_frame({"Revenue": fin["revenue"], "Operating income": fin["operating_income"]})
    if not df.empty:
        st.bar_chart(df, stack=False, y_label=f"{ccy} {unit}".strip())

with tabs[1]:
    if phase:
        st.markdown(f"#### Phase {phase} of 5: {pinfo['name']}")
        st.write(("You've set this phase manually. The automatic test said: " if overridden else "") + ph["reason"])
    else:
        st.write(ph["reason"])
    st.markdown("**The three signals**")
    for q, yes, detail in ph["signals"]:
        st.markdown(f"{'✅' if yes else '❌'} **{q}** {detail}")
    strip = st.columns(5)
    for n, p in A.PHASES.items():
        strip[n - 1].markdown(f"**▶ {n}. {p['name']}**" if n == phase else
                              f"<span style='opacity:.5'>{n}. {p['name']}</span>", unsafe_allow_html=True)
    if phase:
        a, b, c = st.columns(3)
        a.markdown(f"**Value comes from**  \n{pinfo['value_from']}")
        b.markdown(f"**Key metric to watch**  \n{pinfo['key_metric']}")
        c.markdown(f"**Judge management**  \n{pinfo['judge_mgmt'].capitalize()}")
        st.markdown(f"**Valuation for this phase.** {pinfo['value_note']}")
    st.caption("The metrics that matter change completely by phase. Judging a hyper-growth company on profit, "
               "or a mature one on revenue growth, is the most common analytical mistake.")

with tabs[2]:
    st.markdown("**Why can't a well-funded competitor take these customers?**")
    show_checks(checks, "Moat")
    df, _ = yearly_frame({"Gross margin": m["gross_margin"]}, scale_to_billions=False)
    if not df.empty:
        st.line_chart(df * 100, y_label="Gross margin (%)")
    st.multiselect("Moat sources you can see", ["Network effects", "Switching costs", "Cost advantage",
                                                 "Intangibles (brand, patents, licences)", "Efficient scale"],
                   key=k + "moat_src")
    st.checkbox("Score the moat myself", key=k + "moat_on")
    st.slider("Moat strength", 0.0, 5.0, 2.5, 0.5, key=k + "moat", disabled=not ss.get(k + "moat_on"))
    st.caption("Your score counts for 20% of the business score once you switch it on.")

with tabs[3]:
    show_checks(checks, "Management")
    a, b, c = st.columns(3)
    a.metric("Insider ownership", pct(co["insider_pct"]))
    b.metric("Cash returned", pct(m["capital_return_ratio"], 0), help="Dividends plus buybacks, as a share of operating cash flow")
    c.metric("Stock-based pay", pct(m["sbc_pct_rev"]), help="As a share of revenue")
    df, unit = yearly_frame({"Shares outstanding": fin["shares"]})
    if not df.empty:
        st.line_chart(df, y_label=f"Shares ({unit})" if unit else "Shares")
    if phase:
        st.markdown(f"**For this phase, judge management {pinfo['judge_mgmt']}.** Read what they said three years "
                    "ago and compare it with what happened.")
    st.checkbox("Score management myself", key=k + "mgmt_on")
    st.slider("Management and capital allocation", 0.0, 5.0, 2.5, 0.5, key=k + "mgmt",
              disabled=not ss.get(k + "mgmt_on"))

with tabs[4]:
    show_checks(checks, "Growth & profits")
    df, _ = yearly_frame({"Gross": m["gross_margin"], "Operating": m["op_margin"],
                          "Free cash flow": m["fcf_margin"]}, scale_to_billions=False)
    if not df.empty:
        st.line_chart(df * 100, y_label="Margin (%)")
    st.caption("Growth without returns consumes cash; returns without growth stagnate. "
               "Look for margins widening as the company scales.")

with tabs[5]:
    flagged = [c for c in checks if c["status"] in ("fail", "warn")]
    if flagged:
        st.markdown("**Weak spots from the checks**")
        show_checks(sorted(flagged, key=lambda c: c["status"] != "fail"))
    else:
        st.write("None of the automatic checks raised a concern.")
    st.markdown("**Balance sheet**")
    show_checks(checks, "Balance sheet")
    st.text_area("Your thesis: why you'd own it", key=k + "thesis")
    st.text_area("What would make you wrong? List the three things that would break the thesis "
                 "(customer concentration, regulation, technology shift…).", key=k + "risks")
    st.caption("Writing these down now is what lets you tell a broken thesis from a falling price later. "
               "Save the analysis to keep them.")

with tabs[6]:
    vrows = [{"Method": meth, "Value per share": money(values[meth], ccy), "Weight": f"{weights.get(meth, 0)}%"}
             for meth in METHODS if values[meth] is not None or weights.get(meth)]
    st.dataframe(pd.DataFrame(vrows), hide_index=True, width="stretch")
    chart_df = pd.DataFrame([{"Method": meth, "Value": values[meth]} for meth in METHODS
                             if values[meth] is not None and weights.get(meth)] +
                            ([{"Method": "Blended", "Value": fair}] if fair else []))
    if not chart_df.empty:
        bars = alt.Chart(chart_df).mark_bar().encode(
            x=alt.X("Value:Q", title=f"Value per share ({ccy})"),
            y=alt.Y("Method:N", sort=None, title=None),
            color=alt.condition(alt.datum.Value > price, alt.value("#2a9d8f"), alt.value("#e76f51")),
            tooltip=["Method", alt.Tooltip("Value:Q", format=",.2f")],
        )
        line = alt.Chart(pd.DataFrame({"Price": [price]})).mark_rule(
            strokeDash=[5, 4], size=2, color="#8a8a8a").encode(x="Price:Q")
        st.altair_chart(bars + line, width="stretch")
        st.caption("Weighted methods only. The dashed line is today's price; teal is above it, orange below.")

    with st.expander("DCF details", expanded=False):
        if not dcf_res:
            st.write("The DCF needs positive free cash flow and a share count.")
        else:
            if not weights.get("DCF"):
                st.info(f"The DCF isn't weighted for the {pinfo['name']} phase; it's shown for reference.")
            a, b, c = st.columns(3)
            a.metric("Enterprise value", big(dcf_res["ev"], ccy))
            b.metric("Less net debt", big(net_debt, ccy))
            c.metric("Value per share", money(dcf_res["per_share"], ccy))
            st.dataframe(pd.DataFrame({
                "Year": range(1, years + 1),
                "Growth": [pct(g) for g in dcf_res["growth_rates"]],
                "Free cash flow": [big(f, ccy) for f in dcf_res["flows"]],
                "Present value": [big(p, ccy) for p in dcf_res["pv_flows"]],
            }), hide_index=True, width="stretch")
            grid = V.sensitivity(fcf0, growth, years, tg, disc, net_debt, shares, fade)
            sens = pd.DataFrame(grid).T
            sens.index = [f"Discount {pct(r)}" for r in sens.index]
            sens.columns = [f"Long-run {pct(g)}" for g in sens.columns]

            def shade(v):
                if missing(v):
                    return ""
                if v >= price * (1 + thr):
                    return "background-color: rgba(42,157,143,.25)"
                if v <= price * (1 - thr):
                    return "background-color: rgba(231,111,81,.25)"
                return ""

            st.markdown("**Value per share as the two key assumptions change**")
            st.dataframe(sens.style.format("{:,.2f}", na_rep="—").map(shade), width="stretch")
            st.caption("If the colours flip within this grid, the answer depends on assumptions you can't be sure of.")

    with st.expander("What the price implies (reverse DCF)", expanded=True):
        rev = None
        if fcf0 and fcf0 > 0 and shares:
            rev = V.reverse_dcf(price, fcf0, years, tg, disc, net_debt, shares, fade)
        if not rev:
            st.write("A reverse DCF needs positive free cash flow.")
        elif rev["bound"] == "low":
            st.write("Even if free cash flow shrank 50% a year, the DCF would beat today's price. "
                     "The market is pricing in a collapse, or the data is off.")
        elif rev["bound"] == "high":
            st.write("The price needs more than 100% growth a year, so it isn't priced on current cash flow.")
        else:
            g = rev["growth"]
            st.metric("Growth the price assumes", pct(g))
            st.write(f"To be worth {money(price, ccy)}, free cash flow needs to grow about {pct(g)} a year at first"
                     f"{', easing to ' + pct(tg) if fade else ''} over {years} years, at a {pct(disc)} discount rate.")
            ref = hist_g if hist_g is not None else growth
            st.caption(f"Your forecast: {pct(growth)}. Past growth: {pct(hist_g)}.")
            if g > ref + 0.05:
                st.write("The market expects much faster growth than the business has shown. "
                         "Ask what would make that happen.")
            elif g < ref - 0.05:
                st.write("The market expects much slower growth than the business has shown. "
                         "Either it sees a problem coming, or there's an opportunity.")
            else:
                st.write("The market's expectation is close to the company's track record.")

    with st.expander("Multiples and peers"):
        st.dataframe(pd.DataFrame([
            {"Method": "P/E", "Company figure": money(co["eps"], ccy) + " EPS", "Fair multiple": f"{t_pe:.1f}x"},
            {"Method": "EV/EBITDA", "Company figure": big(co["ebitda"], ccy) + " EBITDA", "Fair multiple": f"{t_ev:.1f}x"},
            {"Method": "P/S", "Company figure": big(co["revenue"], ccy) + " revenue", "Fair multiple": f"{t_ps:.2f}x"},
            {"Method": "P/GP", "Company figure": big(co["gross_profit"], ccy) + " gross profit", "Fair multiple": f"{t_pgp:.2f}x"},
            {"Method": "P/B", "Company figure": money(co["bvps"], ccy) + " book/share", "Fair multiple": f"{t_pb:.2f}x"},
            {"Method": "Graham", "Company figure": "√(22.5 × EPS × book/share)", "Fair multiple": "—"},
        ]), hide_index=True, width="stretch")
        if peers:
            st.dataframe(pd.DataFrame([{
                "Ticker": p["symbol"], "Name": p["name"], "P/E": p["pe"], "EV/EBITDA": p["ev_ebitda"],
                "P/S": p["ps"], "P/GP": p["pgp"], "P/B": p["pb"],
            } for p in peers]).style.format(
                {c: "{:.1f}" for c in ("P/E", "EV/EBITDA", "P/S", "P/GP", "P/B")}, na_rep="—"),
                hide_index=True, width="stretch")
            st.caption("Fair multiples default to the peer medians, leaving out negatives and outliers.")
        else:
            st.caption("Add peer tickers in the sidebar to base fair multiples on comparable companies.")

with tabs[7]:
    st.dataframe(pd.DataFrame([
        ("Price", money(price, ccy)), ("Shares outstanding", big(shares)),
        ("Market cap", big(co["market_cap"], ccy)), ("EPS (latest year)", money(co["eps"], ccy)),
        ("Book value per share", money(co["bvps"], ccy)), ("Return on invested capital", pct(m["roic"])),
        ("Total debt", big(co["debt"], ccy)), ("Cash and short-term investments", big(co["cash"], ccy)),
        ("Net debt", big(net_debt, ccy)), ("Beta", "—" if missing(co["beta"]) else f"{co['beta']:.2f}"),
    ], columns=["Item", "Value"]), hide_index=True, width="stretch")
    lines = {"Revenue": "revenue", "Gross profit": "gross_profit", "Operating income": "operating_income",
             "Net income": "net_income", "Operating cash flow": "ocf", "Free cash flow": "fcf",
             "Stock-based pay": "sbc", "Dividends paid": "dividends", "Buybacks": "buybacks"}
    years_all = sorted({y for key in lines.values() for y in fin[key] if y != "TTM"}, reverse=True)
    if years_all:
        st.markdown(f"**Statements ({ccy})**")
        st.dataframe(pd.DataFrame({y: {name: big(fin[key].get(y)) for name, key in lines.items()}
                                   for y in years_all}), width="stretch")
    st.caption("Source: Yahoo Finance via yfinance, usually 4 years of annual statements. Figures can be "
               "stale or wrong, so check anything important against the company's annual report.")
