"""VIS-07 Foundation Explorer and VIS-08 Validation Center."""
import streamlit as st

from cie import consumption
from cie.contracts import TABLES
from ui import context as ctx
from ui import theme

from . import select_run

CURRENT = "Current release evidence"
LATEST = "Selected run's latest verification"


def explorer(root, validation_page=None):
    st.header("VIS-07 · Foundation Explorer")
    manifest = select_run(root)
    if validation_page is not None:
        st.page_link(validation_page, label="Open the Validation Center (VIS-08)")
    config_tab, data_tab, history_tab, provenance_tab = st.tabs(
        ["Configuration", "Dataset Explorer", "Run History", "Provenance"])
    current = ctx.pointer_run_id(root)
    inspected = None if manifest is None else ctx.run_context(manifest, current, "VIS-07")

    with config_tab:
        if manifest is not None:
            theme.source_context(inspected)
            try:
                st.json(ctx.run_config(root, manifest))
            except ctx.ReadError as exc:
                theme.state(ctx.ERROR, str(exc))

    with data_tab:
        st.subheader("Published release")
        name = st.selectbox("Table", list(TABLES))
        release = ctx.published(root, "VIS-07", name)
        theme.state(release.availability, release.message)
        if release.pointer is not None:
            theme.source_context(release.context)
            total = (release.manifest.get("row_counts") or {}).get(name)
            st.caption(f"Published view `{name}` · preview of at most {ctx.PREVIEW_LIMIT} rows · "
                       f"showing {len(release.rows)} · manifest row count: "
                       f"{ctx.UNAVAILABLE if total is None else total}")
            theme.table(release.rows)
        if manifest is not None:
            with st.expander("Inspect the selected run's CANDIDATE data (not a published release)"):
                candidate = st.selectbox("Candidate table", list(TABLES))
                st.caption(f"CANDIDATE, non-published data · run `{manifest['run_id']}` · "
                           f"first {ctx.PREVIEW_LIMIT} rows at most")
                try:
                    theme.table(ctx.candidate_rows(root, manifest["run_id"], candidate))
                except ctx.ReadError as exc:
                    theme.state(ctx.ERROR, str(exc))

    with history_tab:
        runs, _ = ctx.load_runs(root)
        if not runs:
            theme.state(ctx.UNAVAILABLE, "No run history.")
        else:
            st.caption("Publication status is historical. The current-release marker comes from "
                       "the release pointer and does not assert that the release is verified.")
            try:
                complete = [{**{k: None for k in ("scenario_id", "seed", "started_at",
                                                  "publication_status")}, **m} for m in runs]
                theme.table(consumption.run_history(root, complete))
            except Exception as exc:
                theme.state(ctx.ERROR, f"Run history unavailable: {type(exc).__name__}")

    with provenance_tab:
        if manifest is not None:
            st.subheader("Selected run")
            theme.source_context(inspected)
            st.json(manifest)
        st.subheader("Current release")
        # Same snapshot as the Dataset Explorer: one pointer resolution per render.
        theme.state(release.availability, release.message)
        if release.pointer is not None:
            theme.source_context(release.context)
            st.json(release.pointer)


def validation_center(root):
    st.header("VIS-08 · Validation Center")
    st.write("Stored evidence only. Verification and publication cannot be run from here.")
    mode = st.radio("Evidence", [CURRENT, LATEST], horizontal=True)
    if mode == CURRENT:
        release = ctx.published(root, "VIS-08")
        theme.state(release.availability, release.message)
        if release.pointer is not None:
            theme.source_context(release.context)
        if release.availability == ctx.AVAILABLE:
            st.markdown(f"Historical proof attempt `{release.context['verification_attempt_id']}`")
            theme.evidence(release.evidence)
    else:
        manifest = select_run(root)
        if manifest is None:
            return
        st.caption("Manifest gate values are stored claims; evidence availability below is checked "
                   "separately against the selected verification attempt.")
        theme.source_context(ctx.run_context(manifest, ctx.pointer_run_id(root), "VIS-08"))
        summary, items = ctx.latest_evidence(root, manifest)
        st.markdown(f"Latest verification: **{summary['state']}** · attempt "
                    f"`{summary['attempt_id'] or ctx.UNAVAILABLE}`")
        if summary["failure"]:
            st.error("Latest verification failed. Failure context:")
            st.json(summary["failure"])
        theme.evidence(items)
    st.subheader("Later gates")
    theme.table([{"gate": gate, "status": ctx.NOT_APPLICABLE,
                  "reason": "not part of the computational foundation"}
                 for gate in ctx.FUTURE_GATES])
