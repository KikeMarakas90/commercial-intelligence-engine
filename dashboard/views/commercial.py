"""VIS-01 to VIS-04: reachable, explicitly not implemented, no data."""
import streamlit as st

from ui import context as ctx
from ui import theme

MODULES = {
    "VIS-01": ("Performance Overview", "Governed performance metrics"),
    "VIS-02": ("Economic Attribution", "PVM/PVMC, including margin compression attribution"),
    "VIS-03": ("Customer Dynamics", "Cohorts, retention and churn"),
    "VIS-04": ("Drift & Signal Observatory", "Signal and drift metrics, and alerts"),
}


def render(code: str) -> None:
    title, scope = MODULES[code]
    st.header(f"{code} · {title}")
    theme.state(ctx.NOT_IMPLEMENTED, f"{scope}: no implemented metric contract exists.")
    st.write("No values, periods or filters are shown, so none can be mistaken for results. "
             "Existing foundation data is available under System Assurance.")


def performance():
    render("VIS-01")


def attribution():
    render("VIS-02")


def customers():
    render("VIS-03")


def drift():
    render("VIS-04")
