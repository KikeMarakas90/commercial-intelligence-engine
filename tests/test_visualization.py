"""CIE-VIS-IMP-001 acceptance. Isolated roots with real DuckDB and Parquet releases."""
import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from conftest import ROOT
from cie import consumption
from cie.contracts import TABLES
from cie.orchestration.pipeline import FoundationPipeline, VerificationError

sys.path.insert(0, str(ROOT / "dashboard"))
from ui import context as ctx  # noqa: E402
from views.lab import _record as lab_record  # noqa: E402

ROUTES = ["performance", "attribution", "customers", "drift",
          "scenario_lab", "comparison", "explorer", "validation_center"]


def make_pipeline(root: Path) -> FoundationPipeline:
    shutil.copytree(ROOT / "config", root / "config")
    defaults = root / "config" / "defaults.yaml"
    defaults.write_text(defaults.read_text(encoding="utf-8")
                        .replace("customers: 500", "customers: 30")
                        .replace('"2025-12-31"', '"2023-03-31"'), encoding="utf-8")
    return FoundationPipeline(root, root / "config")


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    """One published S00, an unpublished S00 repeat and nothing else."""
    root = tmp_path_factory.mktemp("vis")
    pipe = make_pipeline(root)
    first = pipe.run("S00", 42, publish=True)
    repeat = pipe.run("S00", 42, publish=False)
    return root, first, repeat


@pytest.fixture
def release(template, tmp_path):
    source, first, repeat = template
    root = tmp_path / "root"
    shutil.copytree(source, root)
    return root, first, repeat


def pointer_path(root):
    return root / "data" / "published" / "current_release.json"


def edit_json(path, change):
    value = json.loads(path.read_text(encoding="utf-8"))
    change(value)
    path.write_text(json.dumps(value), encoding="utf-8")


def digests(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _script(route, root):
    from pathlib import Path
    from views import assurance, commercial, lab
    if route in ("performance", "attribution", "customers", "drift"):
        getattr(commercial, route)()
    elif route in ("scenario_lab", "comparison"):
        getattr(lab, route)(Path(root))
    else:
        getattr(assurance, route)(Path(root))


def render(route, root):
    app = AppTest.from_function(_script, args=(route, str(root)), default_timeout=120).run()
    assert not app.exception, [e.value for e in app.exception]
    return app


def text(app):
    kinds = ("markdown", "info", "warning", "error", "success", "caption", "header", "subheader")
    return "\n".join(str(e.value) for kind in kinds for e in getattr(app, kind))


# --- navigation and availability ----------------------------------------------

def test_entry_point_defaults_to_foundation_explorer(release, monkeypatch):
    monkeypatch.setenv("CIE_UI_ROOT", str(release[0]))
    app = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=120).run()
    assert not app.exception
    assert "VIS-07 · Foundation Explorer" in text(app)


@pytest.mark.parametrize("route", ROUTES)
def test_every_route_renders_on_an_empty_root(route, tmp_path):
    app = render(route, tmp_path)
    assert "PASS" not in text(app)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("route", ROUTES)
def test_every_route_renders_on_a_release(route, release):
    render(route, release[0])


@pytest.mark.parametrize("route", ROUTES[:4])
def test_commercial_modules_show_no_values(route, release):
    app = render(route, release[0])
    assert "NOT_IMPLEMENTED" in text(app)
    assert not app.dataframe and not app.metric and not app.selectbox and not app.button


def test_empty_root_is_unavailable_not_zero_or_pass(tmp_path):
    state = ctx.published(tmp_path, "VIS-07", "fact_transactions")
    assert (state.availability, state.rows, state.pointer) == (ctx.UNAVAILABLE, None, None)
    assert ctx.load_runs(tmp_path) == ([], [])


# --- correspondence and identity ----------------------------------------------

def test_published_rows_identity_and_counts_match_c15_and_manifest(release):
    root, first, repeat = release
    pointer = json.loads(pointer_path(root).read_text(encoding="utf-8"))
    for table in TABLES:
        state = ctx.published(root, "VIS-07", table)
        assert state.availability == ctx.AVAILABLE
        assert state.rows == consumption.read_published(root, table, ctx.PREVIEW_LIMIT)
        assert len(state.rows) == min(state.manifest["row_counts"][table], ctx.PREVIEW_LIMIT)
    for key in ("release_id", "dataset_id", "run_id", "verification_attempt_id", "published_at"):
        assert state.context[key] == pointer[key]
    assert state.context["run_id"] == first
    assert [(e.gate, e.status, len(e.checks)) for e in state.evidence] == [
        ("G1", "PASS", 20), ("G2", "PASS", 15)]


def test_repeat_run_shares_dataset_but_is_not_the_release(release):
    root, first, repeat = release
    runs = {m["run_id"]: m for m in ctx.load_runs(root)[0]}
    assert first != repeat and runs[first]["dataset_id"] == runs[repeat]["dataset_id"]
    current = ctx.pointer_run_id(root)
    assert ctx.run_context(runs[first], current, "VIS-07")["is_current_release"]
    other = ctx.run_context(runs[repeat], current, "VIS-07")
    assert not other["is_current_release"] and other["release_id"] is None
    assert other["source_mode"] == ctx.RUN_INSPECTION


def test_switching_selected_run_does_not_change_published_context(release):
    root, first, repeat = release
    app = render("explorer", root)
    before = ctx.published(root, "VIS-07").context
    for run_id in (first, repeat):
        app.selectbox[0].set_value(run_id).run()
        assert not app.exception
        contexts = [json.loads(e.value) for e in app.json
                    if '"context_version"' in e.value]
        assert {c["run_id"] for c in contexts if c["source_mode"] == ctx.PUBLISHED} == {first}
        assert {c["run_id"] for c in contexts if c["source_mode"] == ctx.RUN_INSPECTION} == {run_id}
    assert ctx.published(root, "VIS-07").context == before


def test_failed_later_attempt_keeps_historical_published_proof(release):
    root, first, repeat = release
    before = ctx.published(root, "VIS-08")
    (root / "experiments" / "ground_truth" / f"{first}.json").unlink()
    with pytest.raises(VerificationError):
        FoundationPipeline(root, root / "config").verify(first)
    after = ctx.published(root, "VIS-08")
    assert after.availability == ctx.AVAILABLE
    assert after.context["verification_attempt_id"] == before.context["verification_attempt_id"]
    assert [e.fingerprint for e in after.evidence] == [e.fingerprint for e in before.evidence]
    manifest = {m["run_id"]: m for m in ctx.load_runs(root)[0]}[first]
    summary, items = ctx.latest_evidence(root, manifest)
    assert summary["state"] == "FAILED" and summary["failure"]
    assert {e.availability for e in items} == {ctx.NOT_VALIDATED}
    assert not any(e.checks or e.status == "PASS" for e in items)
    app = render("validation_center", root)
    app.radio[0].set_value("Selected run's latest verification").run()
    app.selectbox[0].set_value(first).run()
    assert "FAILED" in text(app) and "NOT_VALIDATED" in text(app)


def test_latest_verification_is_bound_and_complete(release):
    root, first, repeat = release
    manifest = {m["run_id"]: m for m in ctx.load_runs(root)[0]}[repeat]
    summary, items = ctx.latest_evidence(root, manifest)
    assert summary["state"] == "COMPLETE"
    assert [(e.availability, e.status, len(e.checks)) for e in items] == [
        (ctx.AVAILABLE, "PASS", 20), (ctx.AVAILABLE, "PASS", 15)]
    assert all(row["evidence_type"] and row["verification_scope"] for row in items[1].checks)


def test_latest_verification_rejects_changed_manifest_binding(release):
    root, first, _ = release
    path = root / "experiments" / "manifests" / f"{first}.json"
    edit_json(path, lambda m: m["row_counts"].update(fact_transactions=777777))
    manifest = {m["run_id"]: m for m in ctx.load_runs(root)[0]}[first]
    summary, items = ctx.latest_evidence(root, manifest)
    assert summary["state"] == "COMPLETE"
    assert [item.availability for item in items] == [ctx.ERROR, ctx.ERROR]
    assert all("binding" in item.detail for item in items)
    app = render("validation_center", root)
    app.radio[0].set_value("Selected run's latest verification").run()
    app.selectbox[0].set_value(first).run()
    assert "stored claims" in text(app)
    assert "ERROR" in text(app)


def test_broken_latest_alias_never_promotes_stored_manifest_pass(release):
    root, first, _ = release
    (root / "experiments" / "results" / first / "G1.json").write_text("{", encoding="utf-8")
    manifest = {m["run_id"]: m for m in ctx.load_runs(root)[0]}[first]
    summary, items = ctx.latest_evidence(root, manifest)
    assert manifest["validation"]["G1"] == "PASS"
    assert summary["state"] == "COMPLETE"
    assert items[0].availability == ctx.ERROR and items[0].status == "PASS"  # stored, unproven
    assert items[1].availability == ctx.AVAILABLE and items[1].status == "PASS"
    app = render("validation_center", root)
    app.radio[0].set_value("Selected run's latest verification").run()
    app.selectbox[0].set_value(first).run()
    assert "stored claims" in text(app) and "NOT_VALIDATED" in text(app)


@pytest.mark.parametrize("count", [0, "malformed", None])
def test_manifest_row_counts_distinguish_valid_zero_from_missing_or_bad(count, release):
    root, first, _ = release
    path = root / "experiments" / "manifests" / f"{first}.json"
    if count is None:
        edit_json(path, lambda m: m.pop("row_counts"))
    else:
        edit_json(path, lambda m: m["row_counts"].update(fact_transactions=count))
    runs, errors = ctx.load_runs(root)
    if count == 0:
        manifest = next(m for m in runs if m["run_id"] == first)
        assert manifest["row_counts"]["fact_transactions"] == 0
        assert lab_record(manifest)["rows: fact_transactions"] == "0"
        assert not errors
    else:
        assert first not in {m["run_id"] for m in runs}
        assert errors and "row_counts" in errors[0]


@pytest.mark.parametrize("route", ["explorer", "scenario_lab", "comparison"])
@pytest.mark.parametrize("bad_counts", ["malformed", "missing"])
def test_routes_reject_malformed_manifest_without_crashing(route, bad_counts, release):
    root, first, _ = release
    path = root / "experiments" / "manifests" / f"{first}.json"
    if bad_counts == "missing":
        edit_json(path, lambda m: m.pop("row_counts"))
    else:
        edit_json(path, lambda m: m.update(row_counts="malformed"))
    runs, errors = ctx.load_runs(root)
    assert first not in {m["run_id"] for m in runs} and errors
    app = render(route, root)
    assert not app.exception and "Manifest not loaded" in text(app)
    assert "row_counts" in text(app)


def test_missing_identity_field_is_an_error_not_a_crash(release):
    root, first, _ = release
    edit_json(root / "experiments" / "manifests" / f"{first}.json",
              lambda m: m.pop("ground_truth_hash"))
    manifest = {m["run_id"]: m for m in ctx.load_runs(root)[0]}[first]
    _, items = ctx.latest_evidence(root, manifest)
    assert [e.availability for e in items] == [ctx.ERROR, ctx.ERROR]
    assert not any(e.checks for e in items)


def test_later_gates_are_not_applicable(release):
    app = render("validation_center", release[0])
    frame = app.dataframe[-1].value
    assert list(frame["gate"]) == list(ctx.FUTURE_GATES)
    assert set(frame["status"]) == {ctx.NOT_APPLICABLE}


def test_comparison_shows_identical_dataset_and_distinct_runs(release):
    root, first, repeat = release
    app = render("comparison", root)
    assert "Select two distinct runs" in text(app)
    app.multiselect[0].set_value([first, repeat]).run()
    assert not app.exception
    assert "Same dataset identity, two distinct runs." in text(app)
    frame = app.dataframe[0].value.set_index("field")
    assert frame.loc["run_id", "match"] == "different"
    assert frame.loc["dataset_id", "match"] == "identical"
    assert list(frame.columns) == ["Run A", "Run B", "match"]


# --- failure states -------------------------------------------------------------

def _report_path(root, gate="G1"):
    pointer = json.loads(pointer_path(root).read_text(encoding="utf-8"))
    return root / "experiments" / "results" / pointer["run_id"] / pointer["report_paths"][gate]


BREAKS = {
    "malformed_report": lambda root: _report_path(root).write_text("{", encoding="utf-8"),
    "missing_report": lambda root: _report_path(root, "G2").unlink(),
    "malformed_pointer": lambda root: pointer_path(root).write_text("{", encoding="utf-8"),
    "traversal_dataset": lambda root: edit_json(
        pointer_path(root), lambda p: p.update(dataset_id="DS-../../x")),
    "traversal_run": lambda root: edit_json(
        pointer_path(root), lambda p: p.update(run_id="../../x")),
    "unreadable_storage": lambda root: next(
        root.glob("data/canonical/*/foundation.duckdb")).write_bytes(b"not a database"),
    "missing_manifest": lambda root: [p.unlink() for p in (root / "experiments/manifests").glob(
        json.loads(pointer_path(root).read_text())["run_id"] + ".json")],
}


@pytest.mark.parametrize("kind", BREAKS)
def test_broken_release_is_error_with_no_rows_or_badge(kind, release):
    root = release[0]
    BREAKS[kind](root)
    before = digests(root)
    state = ctx.published(root, "VIS-07", "fact_transactions")
    assert (state.availability, state.rows, state.pointer, state.evidence) == (ctx.ERROR, None, None, [])
    assert state.context["release_id"] is None
    for route in ("explorer", "validation_center"):
        app = render(route, root)
        assert ctx.ERROR in text(app) and not app.success
    assert digests(root) == before


@pytest.mark.parametrize("damage", ["missing_release_id", "partial_binding", "all_binding_fields"])
def test_damaged_bound_pointer_is_error_without_rows(damage, release):
    root = release[0]
    if damage == "missing_release_id":
        edit_json(pointer_path(root), lambda p: p.pop("release_id"))
    elif damage == "partial_binding":
        edit_json(pointer_path(root), lambda p: p.pop("verification_attempt_id"))
    else:
        edit_json(pointer_path(root), lambda p: [p.pop(k) for k in (
            "verification_attempt_id", "report_paths", "report_fingerprints")])
    state = ctx.published(root, "VIS-07", "dim_product")
    assert state.availability == ctx.ERROR and state.rows is None and not state.evidence
    assert state.context["release_id"] is None
    assert not ctx.pointer_run_id(root)
    app = render("explorer", root)
    assert "ERROR" in text(app) and not app.success


def test_authentic_legacy_release_is_not_validated_and_still_readable(release):
    root = release[0]
    edit_json(pointer_path(root), lambda p: [p.pop(k) for k in (
        "verification_attempt_id", "report_paths", "report_fingerprints")])
    run_id = json.loads(pointer_path(root).read_text())["run_id"]
    manifest_path = root / "experiments" / "manifests" / f"{run_id}.json"
    edit_json(manifest_path, lambda m: [m.pop(k) for k in (
        "evidence_binding_version", "verification")])
    state = ctx.published(root, "VIS-07", "dim_product")
    assert state.availability == ctx.NOT_VALIDATED and state.rows and not state.evidence
    assert state.context["validation_status"] == ctx.NOT_VALIDATED
    manifest = next(m for m in ctx.load_runs(root)[0] if m["run_id"] == run_id)
    assert ctx.run_context(manifest, None, "VIS-07")["validation_status"].startswith(ctx.NOT_VALIDATED)
    _, items = ctx.latest_evidence(root, manifest)
    assert {e.availability for e in items} == {ctx.NOT_VALIDATED}
    app = render("validation_center", root)
    assert "LEGACY_UNBOUND" in text(app) and not app.success


def test_pointer_change_during_read_discards_the_mixed_result(release, monkeypatch):
    root = release[0]
    original = consumption.read_published

    def changing(*args):
        rows = original(*args)
        edit_json(pointer_path(root), lambda p: p.update(release_id="REL-changed"))
        return rows

    monkeypatch.setattr(ctx.consumption, "read_published", changing)
    state = ctx.published(root, "VIS-07", "dim_product")
    assert (state.availability, state.rows, state.pointer) == (ctx.UNAVAILABLE, None, None)
    assert "Reload" in state.message


def test_malformed_manifest_and_latest_report_are_explicit_errors(release):
    root, first, repeat = release
    manifests = root / "experiments" / "manifests"
    bad = manifests / "RUN-00000000-0000-0000-0000-000000000000.json"
    bad.write_text("{", encoding="utf-8")
    runs, errors = ctx.load_runs(root)
    assert {m["run_id"] for m in runs} == {first, repeat} and len(errors) == 1
    assert ctx.ERROR in text(render("explorer", root))
    manifest = {m["run_id"]: m for m in runs}[repeat]
    attempt = manifest["verification"]["attempt_id"]
    (root / "experiments/results" / repeat / "verification_attempts" / attempt / "G1.json"
     ).write_text("{", encoding="utf-8")
    _, items = ctx.latest_evidence(root, manifest)
    assert [e.availability for e in items] == [ctx.ERROR, ctx.AVAILABLE]
    assert items[0].status == "PASS" and not items[0].checks  # stored claim, no proof


@pytest.mark.parametrize("run_id,table", [
    ("../../published", "dim_product"), ("RUN-" + "0" * 36, "../secret"),
    ("RUN-" + "0" * 36, "dim_product"),
])
def test_candidate_preview_rejects_unsafe_or_missing_input(run_id, table, release):
    with pytest.raises(ctx.ReadError):
        ctx.candidate_rows(release[0], run_id, table)


def test_candidate_preview_is_bounded(release, monkeypatch):
    root, first, _ = release
    monkeypatch.setattr(ctx, "PREVIEW_LIMIT", 10)
    rows = ctx.candidate_rows(root, first, "fact_transactions")
    assert len(rows) == ctx.PREVIEW_LIMIT and rows[0]["transaction_id"]
    path = root / "data" / "staging" / first / "dim_product.canon.jsonl"
    path.write_text("[1]\n", encoding="utf-8")
    with pytest.raises(ctx.ReadError):
        ctx.candidate_rows(root, first, "dim_product")


# --- read-only and ground-truth isolation -------------------------------------

_OPENED: list[str] | None = None


def _audit(event, args):
    if _OPENED is not None and event == "open" and "ground_truth" in str(args[0]):
        _OPENED.append(str(args[0]))


sys.addaudithook(_audit)


def test_rendering_is_read_only_and_never_opens_ground_truth(release, monkeypatch):
    global _OPENED
    root, first, repeat = release

    def forbidden(*args, **kwargs):
        raise AssertionError("the UI must not generate, verify or publish")

    for name in ("run", "verify", "publish"):
        monkeypatch.setattr(FoundationPipeline, name, forbidden)
    before = digests(root)
    _OPENED = []
    try:
        for route in ROUTES:
            app = render(route, root)
            if route == "validation_center":
                app.radio[0].set_value("Selected run's latest verification").run()
            if route == "comparison":
                app.multiselect[0].set_value([first, repeat]).run()
            assert not app.exception and not app.button
        assert _OPENED == []
    finally:
        _OPENED = None
    assert digests(root) == before
