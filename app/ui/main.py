"""Streamlit entry point: `streamlit run app/ui/main.py`."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # streamlit puts app/ui on the path, not the repo root
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from app.services import Services, build_services  # noqa: E402
from app.ui import analyse, performance  # noqa: E402

st.set_page_config(page_title="Stock Analyser", page_icon="📊", layout="wide")

LOCAL = {"localhost", "127.0.0.1", "::1"}
if (st.get_option("server.address") or "") not in LOCAL:
    st.error("**This app is reachable from your network, and it has no login.** Anyone who can reach this "
             "machine can see and change your portfolio. Stop it and start it with `python -m app` "
             "(or `streamlit run app/ui/main.py` from the project folder), which listens on localhost only.")


@st.cache_resource
def services() -> Services:
    return build_services()


def analyse_page():
    # tests inject services (fake data sources) through session state
    analyse.render(st.session_state.get("_services") or services())


def performance_page():
    performance.render(st.session_state.get("_services") or services())


pages = [st.Page(analyse_page, title="Analyse a stock", icon="🔎", url_path="analyse", default=True),
         st.Page(performance_page, title="Portfolio performance", icon="📈", url_path="performance")]
st.navigation(pages).run()
