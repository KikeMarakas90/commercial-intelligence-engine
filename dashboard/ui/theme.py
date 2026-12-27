"""Shared presentation pieces: states, source context and evidence tables."""
import streamlit as st

from . import context as ctx

_BOX = {ctx.AVAILABLE: st.success, ctx.ERROR: st.error,
        ctx.NOT_VALIDATED: st.warning, ctx.UNAVAILABLE: st.info,
        ctx.NOT_IMPLEMENTED: st.info, ctx.NOT_APPLICABLE: st.info}
_MODE = {ctx.PUBLISHED: "Published release", ctx.RUN_INSPECTION: "Run inspection (not the release)",
         ctx.EXPERIMENT_COMPARISON: "Experiment comparison"}


def state(availability: str, message: str) -> None:
    """The state is always written out, so it never depends on color."""
    _BOX[availability](f"**{availability}** · {message}")


def short(value) -> str:
    if not value:
        return ctx.NOT_APPLICABLE
    text = str(value)
    return text if len(text) <= 16 else text[:12] + "…"


def source_context(context: dict) -> None:
    mode = _MODE[context["source_mode"]]
    if context.get("is_current_release"):
        mode = "Run inspection (this run is the current release)"
    parts = [f"**Source:** {mode}", "SYNTHETIC data"]
    if context["release_id"]:
        parts.append(f"release `{short(context['release_id'])}`")
    parts += [f"run `{short(context['run_id'])}`", f"dataset `{short(context['dataset_id'])}`",
              ("validation" if context["source_mode"] == ctx.PUBLISHED else "stored validation")
              + f" `{context['validation_status'] or ctx.UNAVAILABLE}`"]
    st.markdown(" · ".join(parts))
    with st.expander("Full source context"):
        st.json({k: ctx.NOT_APPLICABLE if v is None else v for k, v in context.items()})


def evidence(items: list) -> None:
    for item in items:
        unverified = item.availability != ctx.AVAILABLE and item.status != "NOT_EXECUTED"
        st.subheader(f"{item.gate}: " + (f"{ctx.NOT_VALIDATED} (stored value {item.status})"
                                         if unverified else item.status))
        state(item.availability, item.detail)
        if item.checks:
            st.caption(f"{len(item.checks)} persisted checks · report `{item.path}`"
                       + (f" · SHA-256 `{item.fingerprint}`" if item.fingerprint else ""))
            st.dataframe(item.checks, hide_index=True)


def table(rows: list) -> None:
    st.dataframe(rows, hide_index=True)
