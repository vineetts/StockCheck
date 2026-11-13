"""AppTest entry for the performance page alone."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import streamlit as st  # noqa: E402

from app.ui import performance  # noqa: E402

performance.render(st.session_state["_services"])
