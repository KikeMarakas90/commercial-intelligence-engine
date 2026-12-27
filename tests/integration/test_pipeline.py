import json
import os
import shutil

import pytest
from conftest import ROOT

from cie import consumption
from cie.orchestration import publication
from cie.orchestration.pipeline import FoundationPipeline
from cie.storage import duckdb as store
from cie.validation import fixtures, foundation

HAS_STORE = store.available()


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("cie")
    shutil.copytree(ROOT / "config", tmp / "config")
    defaults = tmp / "config" / "defaults.yaml"
    defaults.write_text(defaults.read_text().replace("customers: 500", "customers: 30")
                        .replace('"2025-12-31"', '"2023-03-31"'))
    pipe = FoundationPipeline(tmp, tmp / "config")
    return pipe, pipe.run("S00", 42, publish=False)


def test_run_produces_traceable_evidence(run):
    pipe, run_id = run
    manifest = pipe.load(run_id)[0]
    assert manifest["dataset_id"] == "DS-" + manifest["dataset_hash"]
    g2 = json.loads((pipe.root / "experiments/results" / run_id / "G2.json").read_text())
    assert all(g2["checks"][f"G2-0{i}"]["status"] == "PASS" for i in range(1, 9))
    assert all(g2["checks"][f"G2-{i:02d}"]["status"] == "PASS" for i in range(9, 14))


@pytest.mark.parametrize("gate,status", [("G1", "FAIL"), ("G2", "FAIL"),
                                         ("G1", "NOT_EXECUTED"), ("G2", "NOT_EXECUTED")])
def test_ft023_ineligible_run_blocks_publication(run, gate, status):
    """The ineligible state is set explicitly, so the result does not depend on the environment."""
    pipe, run_id = run
    path = pipe.manifest_path(run_id)
    original = path.read_text()
    manifest = json.loads(original)
    manifest["validation"].update(G1="PASS", G2="PASS")
    manifest["validation"][gate] = status
    path.write_text(json.dumps(manifest))
    try:
        with pytest.raises(publication.PublicationError, match=f"{gate} is {status}"):
            pipe.publish(run_id)
        assert not (pipe.root / "data/published/current_release.json").exists()
    finally:
        path.write_text(original)


def test_ft024_failed_publication_preserves_previous_release(run, monkeypatch):
    """Publication mechanics only: gate statuses are forced in memory."""
    pipe, run_id = run
    manifest, _, staging = pipe.load(run_id)
    manifest["validation"].update(G1="PASS", G2="PASS")
    manifest["storage_backend"] = "PARQUET_DUCKDB"
    publication.publish(pipe.root, manifest, staging)
    pointer = pipe.root / "data/published/current_release.json"
    before = pointer.read_bytes()

    def broken(*_):
        raise OSError("disk failure")
    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(publication.PublicationError):
        publication.publish(pipe.root, manifest, staging)
    assert pointer.read_bytes() == before
    pointer.unlink()


def test_ft028_modified_asset_fails_verification(run):
    pipe, run_id = run
    path = pipe.root / "data/staging" / run_id / "fact_transactions.canon.jsonl"
    original = path.read_bytes()
    path.write_bytes(original.replace(b'"USD"', b'"EUR"', 1))
    try:
        reports = pipe.verify(run_id)
        assert reports["G1"]["G1-20"]["status"] == "FAIL"
        assert reports["G2"]["G2-05"]["status"] == "FAIL"
    finally:
        path.write_bytes(original)


def test_g2_12_13_check_the_real_run(run):
    pipe, _ = run
    scenario = pipe.config_dir / "scenarios" / "S08-A.yaml"
    scenario.write_text(scenario.read_text().replace("2025-01-01", "2023-02-15"))
    run_id = pipe.run("S08-A", 42, publish=False)
    manifest, cfg, staging = pipe.load(run_id)
    report = pipe.verify(run_id)["G2"]
    for check in ("G2-12", "G2-13"):
        assert report[check]["status"] == "PASS"
        assert report[check]["verification_scope"] == "COMPOSITE"
    # Alter one real pre-intervention row: the fixture still passes, the run check must not.
    tables = foundation.load_candidate(staging, manifest["dataset_id"])
    tables["fact_transactions"][0]["units"] += 1
    outcome = fixtures.against_baseline(tables, manifest["table_hashes"], cfg)
    assert outcome["G2-12"]["status"] == "FAIL"
    assert fixtures.run(cfg)["G2-12"]["status"] == "PASS"


def test_g2_metadata_on_baseline_run(run):
    pipe, run_id = run
    report = pipe.verify(run_id)["G2"]
    assert report["G2-11"]["verification_scope"] == "ENGINE_PROPERTY"
    assert report["G2-12"]["evidence_type"] == "CONTROLLED_FIXTURE"
    assert report["G2-05"]["verification_scope"] == "RUN"
    assert all(c["check_id"] == k for k, c in report.items())


@pytest.mark.skipif(not HAS_STORE, reason="duckdb/pyarrow not installed")
def test_ft020_ft021_storage_round_trip(run):
    pipe, run_id = run
    reports = pipe.verify(run_id)
    assert reports["G1"]["G1-17"]["status"] == "PASS"
    assert reports["G2"]["G2-14"]["status"] == "PASS"


@pytest.mark.skipif(not HAS_STORE, reason="duckdb/pyarrow not installed")
def test_eligible_release_published_and_preserved(run, monkeypatch):
    """Real gate results, no forced states: publish, then fail the next publication."""
    pipe, run_id = run
    pointer = pipe.root / "data/published/current_release.json"
    pipe.verify(run_id)
    pipe.publish(run_id)
    rows = consumption.read_published(pipe.root, "fact_transactions", 5)
    assert rows and rows[0]["dataset_id"] == pipe.load(run_id)[0]["dataset_id"]
    before = pointer.read_bytes()
    second = pipe.run("S00", 43, publish=False)

    def broken(*_):
        raise OSError("disk failure")
    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(publication.PublicationError):
        pipe.publish(second)
    assert pointer.read_bytes() == before
    pointer.unlink()
