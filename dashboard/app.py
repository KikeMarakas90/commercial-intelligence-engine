"""CIE visualization foundation: navigation over persisted evidence. No economic logic."""
import os
import sys
from functools import partial
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
sys.path[:0] = [p for p in (str(PROJECT / "src"), str(HERE)) if p not in sys.path]

from views import assurance, commercial, lab  # noqa: E402

# CIE_UI_ROOT points the read-only UI at another evidence root (isolated tests).
ROOT = Path(os.environ.get("CIE_UI_ROOT") or PROJECT)

st.set_page_config(page_title="Commercial Intelligence Engine", layout="wide")


def page(function, title, path, **kwargs):
    return st.Page(function, title=title, url_path=path, **kwargs)


def bound(function, *args):
    wrapper = partial(function, *args)
    wrapper.__name__ = function.__name__
    return wrapper


validation = page(bound(assurance.validation_center, ROOT), "VIS-08 Validation Center",
                  "validation-center")
navigation = st.navigation({
    "Commercial Intelligence": [
        page(commercial.performance, "VIS-01 Performance Overview", "performance"),
        page(commercial.attribution, "VIS-02 Economic Attribution", "attribution"),
        page(commercial.customers, "VIS-03 Customer Dynamics", "customers"),
        page(commercial.drift, "VIS-04 Drift & Signal Observatory", "drift"),
    ],
    "Experimental Lab": [
        page(bound(lab.scenario_lab, ROOT), "VIS-05 Scenario Lab", "scenario-lab"),
        page(bound(lab.comparison, ROOT), "VIS-06 Experiment Comparison", "comparison"),
    ],
    "System Assurance": [
        page(bound(assurance.explorer, ROOT, validation), "VIS-07 Foundation Explorer",
             "foundation-explorer", default=True),
        validation,
    ],
}, expanded=True)

st.caption("COMMERCIAL INTELLIGENCE ENGINE · foundation 0.1.0 · local synthetic environment · "
           "read-only · not certified")
navigation.run()
