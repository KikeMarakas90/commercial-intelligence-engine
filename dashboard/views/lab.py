"""VIS-05 and VIS-06: metadata from existing runs. No execution, deltas or rankings."""
import streamlit as st

from cie.contracts import TABLES
from ui import context as ctx
from ui import theme

from . import select_run


def _record(manifest: dict) -> dict:
    ctx.validate_manifest_for_ui(manifest)
    validation = manifest.get("validation") or {}
    verification = manifest.get("verification") or {}
    counts = manifest.get("row_counts") or {}
    record = {key: manifest.get(key) for key in (
        "run_id", "scenario_id", "scenario_version", "seed", "dataset_id", "engine_version",
        "config_hash", "started_at", "publication_status", "publication_outcome")}
    record["verification"] = verification.get("status", "LEGACY_UNBOUND")
    for gate in ctx.GATES:
        record[gate] = validation.get(gate, "NOT_EXECUTED")
    for name in TABLES:
        record[f"rows: {name}"] = counts.get(name)
    return {k: ctx.UNAVAILABLE if v is None else str(v) for k, v in record.items()}


def _config(root, manifest):
    try:
        st.json(ctx.run_config(root, manifest))
    except ctx.ReadError as exc:
        theme.state(ctx.ERROR, str(exc))


def scenario_lab(root):
    st.header("VIS-05 · Scenario Lab")
    st.write("Persisted scenario settings and run outcomes. Read-only: nothing is generated here.")
    manifest = select_run(root)
    if manifest is None:
        return
    theme.source_context(ctx.run_context(manifest, ctx.pointer_run_id(root), "VIS-05"))
    runs, errors = ctx.load_runs(root)
    for message in errors:
        theme.state(ctx.ERROR, f"Manifest not loaded. {message}")
    st.subheader("Runs by scenario")
    theme.table([{key: str(_record(m)[key]) for key in (
        "scenario_id", "scenario_version", "seed", "run_id", "publication_outcome", "verification")}
        for m in runs])
    st.subheader("Resolved configuration of the selected run")
    _config(root, manifest)


def comparison(root):
    st.header("VIS-06 · Experiment Comparison")
    st.write("Side-by-side facts from two existing runs. No performance, statistical or causal "
             "comparison is made.")
    runs, errors = ctx.load_runs(root)
    for message in errors:
        theme.state(ctx.ERROR, f"Manifest not loaded. {message}")
    if len(runs) < 2:
        theme.state(ctx.UNAVAILABLE, f"Two runs are needed; {len(runs)} readable run(s) exist.")
        return
    by_id = {m["run_id"]: m for m in runs}
    chosen = st.multiselect(
        "Choose two runs", list(by_id), max_selections=2,
        format_func=lambda r: f"{r} · {by_id[r].get('scenario_id')} · seed {by_id[r].get('seed')}")
    if len(chosen) != 2:
        theme.state(ctx.UNAVAILABLE, "Select two distinct runs to compare.")
        return
    a, b = (by_id[r] for r in chosen)
    current = ctx.pointer_run_id(root)
    for label, manifest in (("Run A", a), ("Run B", b)):
        st.markdown(f"**{label}**")
        theme.source_context(ctx.run_context(manifest, current, "VIS-06",
                                             ctx.EXPERIMENT_COMPARISON))
    same = a.get("dataset_id") is not None and a.get("dataset_id") == b.get("dataset_id")
    st.info("Same dataset identity, two distinct runs." if same
            else "The runs have different dataset identities.")
    left, right = _record(a), _record(b)
    theme.table([{"field": key, "Run A": left[key], "Run B": right[key],
                  "match": "identical" if left[key] == right[key] else "different"}
                 for key in left])
    for column, label, manifest in zip(st.columns(2), ("Run A", "Run B"), (a, b)):
        with column:
            with st.expander(f"{label} resolved configuration"):
                _config(root, manifest)
