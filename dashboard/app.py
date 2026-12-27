"""Foundation Explorer: read-only view of persisted evidence. No economic logic."""
import json
import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cie import consumption  # noqa: E402
from cie.contracts import TABLES  # noqa: E402

st.set_page_config(page_title="CIE Foundation Explorer", layout="wide")
st.title("CIE · Computational Foundation v0.1.0")


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


manifests = sorted((read(p) for p in (ROOT / "experiments/manifests").glob("RUN-*.json")),
                   key=lambda m: m["started_at"], reverse=True)
if not manifests:
    st.info("NOT_EXECUTED — no persisted runs. Use: python -m cie run --scenario S00 --seed 42")
    st.stop()

run_id = st.selectbox("Run", [m["run_id"] for m in manifests])
m = next(x for x in manifests if x["run_id"] == run_id)
results = ROOT / "experiments/results" / run_id
config_tab, data_tab, history, gates, provenance = st.tabs(
    ["Configuration", "Dataset Explorer", "Run History", "Validation Center", "Provenance"])

with config_tab:
    st.json(read(results / "resolved_config.json"))
with data_tab:
    # Observable canonical assets only, never ground truth.
    release = consumption.current_release(ROOT)
    st.subheader("Published release")
    if release:
        st.caption(f"{release['dataset_id']} · run {release['run_id']} · read-only, first 500 rows")
        name = st.selectbox("Table", list(TABLES))
        st.dataframe(consumption.read_published(ROOT, name))
    else:
        st.info("No published release.")
    with st.expander("Inspect the selected run's CANDIDATE data (not a published release)"):
        directory = ROOT / "data/staging" / run_id
        names = sorted(p.name.removesuffix(".canon.jsonl") for p in directory.glob("*.canon.jsonl"))
        if names:
            candidate = st.selectbox("Candidate table", names)
            with (directory / f"{candidate}.canon.jsonl").open(encoding="utf-8") as fh:
                st.dataframe([json.loads(line) for _, line in zip(range(500), fh)])
with history:
    st.dataframe(consumption.run_history(ROOT, manifests))
with gates:
    for gate in ("G1", "G2"):
        report = read(results / f"{gate}.json")
        st.subheader(f"{gate}: {report['status'] if report else 'NOT_EXECUTED'}")
        if report:
            st.dataframe([{"check": k, **v} for k, v in report["checks"].items()])
with provenance:
    st.json(m)
