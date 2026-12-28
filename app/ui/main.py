"""Run with: streamlit run app/ui/main.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))    # so `app` imports without installing

import streamlit as st  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

from app.config import ROOT  # noqa: E402
from app.ui import analyse, exposure  # noqa: E402

load_dotenv(ROOT / ".env")
st.set_page_config(page_title="Stock Analyser", page_icon=":material/query_stats:", layout="wide")
if warning := exposure.problem():
    st.error(warning, icon=":material/lock_open:")
st.navigation([st.Page(analyse.page, title="Analyse", url_path="analyse")]).run()
