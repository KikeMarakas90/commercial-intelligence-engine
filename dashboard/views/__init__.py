"""Read-only module views. No analytical or business logic."""
import streamlit as st

from ui import context as ctx
from ui import theme


def select_run(root, label: str = "Run for inspection"):
    """Shared run selection. Returns None after showing why nothing is available."""
    runs, errors = ctx.load_runs(root)
    for message in errors:
        theme.state(ctx.ERROR, f"Manifest not loaded. {message}")
    if not runs:
        theme.state(ctx.UNAVAILABLE, "No readable persisted runs (NOT_EXECUTED).")
        return None
    by_id = {m["run_id"]: m for m in runs}
    ids = list(by_id)
    # The widget is keyed; "selected_run" carries the choice across pages.
    if st.session_state.get("run_widget") not in ids:
        previous = st.session_state.get("selected_run")
        st.session_state["run_widget"] = previous if previous in ids else ids[0]
    run_id = st.selectbox(
        label, ids, key="run_widget",
        format_func=lambda r: f"{r} · {by_id[r].get('scenario_id')} · seed {by_id[r].get('seed')}")
    st.session_state["selected_run"] = run_id
    return by_id[run_id]
