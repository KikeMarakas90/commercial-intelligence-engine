"""Regression tests for the five residual CIE-RVS-003 findings."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from cie.orchestration import pipeline as pm, publication
from cie.validation import foundation
from cie.validation.fixtures import FIXTURE_VERSION
from test_ra2_acceptance import pipe, create_run, create_current_release, fail_publication


def test_f01_no_fallible_cleanup_after_pointer_commit(pipe, monkeypatch):
    _, _, before = create_current_release(pipe)
    run_id, _, _ = create_run(pipe, seed=43)
    pointer_path = pipe.root / "data/published/current_release.json"
    original_unlink = Path.unlink

    def fail_pointer_cleanup(path, *args, **kwargs):
        if path.name.startswith(".current_release.json.") and path.name.endswith(".tmp"):
            raise OSError("injected post-replace cleanup error")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_pointer_cleanup)
    pointer = pipe.publish(run_id)
    assert pointer["run_id"] == run_id
    assert pointer_path.read_bytes() != before
    assert pm.validate_release_pointer(pipe.root, pointer) == pointer
    manifest, _, _ = pipe.load(run_id)
    assert manifest["publication_status"] == "PUBLISHED"
    assert manifest["publication_outcome"] == "COMMITTED"


def test_f01_repeated_bookkeeping_failure_is_still_postcommit(pipe, monkeypatch):
    run_id, _, _ = create_run(pipe)
    pointer_path = pipe.root / "data/published/current_release.json"
    original = pm.write_json

    def fail_bookkeeping(path, obj):
        if path == pipe.manifest_path(run_id) and obj.get("publication_outcome") == "COMMITTED":
            raise OSError("injected persistent bookkeeping error")
        return original(path, obj)

    monkeypatch.setattr(pm, "write_json", fail_bookkeeping)
    with pytest.raises(publication.PostCommitBookkeepingError) as first:
        pipe.publish(run_id)
    before = pointer_path.read_bytes()
    with pytest.raises(publication.PostCommitBookkeepingError) as retry:
        pipe.publish(run_id)
    assert first.value.committed and retry.value.committed
    assert first.value.release_id == retry.value.release_id
    assert pointer_path.read_bytes() == before
    assert pipe.load(run_id)[0]["publication_status"] != "REJECTED"
    monkeypatch.setattr(pm, "write_json", original)
    assert pipe.publish(run_id) == json.loads(before)
    assert pointer_path.read_bytes() == before


@pytest.mark.parametrize("all_manifest_writes_fail", [False, True])
def test_f02_failed_invalidation_disqualifies_old_attempt(pipe, monkeypatch, all_manifest_writes_fail):
    _, _, previous = create_current_release(pipe)
    run_id, manifest, _ = create_run(pipe, seed=43)
    attempt = manifest["verification"]["attempt_id"]
    root = pipe.root / "experiments/results" / run_id
    historical = (root / "verification_attempts" / attempt / "G1.json").read_bytes()
    original = pm.write_json

    def fail_invalidation(path, obj):
        if path == pipe.manifest_path(run_id) and (
                all_manifest_writes_fail or obj.get("verification", {}).get("status") == "IN_PROGRESS"):
            raise OSError("injected manifest I/O failure")
        return original(path, obj)

    monkeypatch.setattr(pm, "write_json", fail_invalidation)
    with pytest.raises(pm.EvidenceWriteError):
        pipe.verify(run_id)
    assert not (root / "G1.json").exists()
    assert not (root / "G2.json").exists()
    assert (root / "verification_attempts" / attempt / "G1.json").read_bytes() == historical
    monkeypatch.setattr(pm, "write_json", original)
    # Actual fresh interpreter, not merely a new object: restored I/O does not
    # resurrect the old attempt. On the all-writes-failed path its manifest still
    # says COMPLETE, but the aliases have been durably revoked.
    program = """
import sys
from pathlib import Path
from cie.orchestration.pipeline import FoundationPipeline
from cie.orchestration.publication import PublicationError
p=FoundationPipeline(Path(sys.argv[1]), Path(sys.argv[2]))
try:
    p.publish(sys.argv[3])
except PublicationError:
    print("REJECTED")
else:
    raise RuntimeError("revoked proof was published")
"""
    proc = subprocess.run([sys.executable, "-c", program, str(pipe.root), str(pipe.config_dir), run_id],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "REJECTED"
    pointer_path = pipe.root / "data/published/current_release.json"
    assert pointer_path.read_bytes() == previous
    pipe.verify(run_id)
    assert pipe.load(run_id)[0]["verification"]["attempt_id"] != attempt
    assert pipe.publish(run_id)["run_id"] == run_id


def test_f02_alias_revocation_failure_still_disqualifies_manifest(pipe, monkeypatch):
    run_id, _, _ = create_run(pipe)
    root = pipe.root / "experiments/results" / run_id
    original = Path.unlink
    def fail_alias(path, *args, **kwargs):
        if path == root / "G1.json":
            raise OSError("injected alias unlink failure")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "unlink", fail_alias)
    with pytest.raises(pm.EvidenceWriteError):
        pipe.verify(run_id)
    assert pipe.load(run_id)[0]["verification"]["status"] == "FAILED"
    fail_publication(pipe, run_id)


def test_f03_fresh_runtime_is_bound_and_mismatch_blocks_publish(pipe, monkeypatch):
    run_id, generated, _ = create_run(pipe)
    original = pm.metadata.version

    def different(name):
        return "0.0.0" if name.lower() == "streamlit" else original(name)

    monkeypatch.setattr(pm.metadata, "version", different)
    # Even a previously valid attempt cannot be newly published in a mismatched runtime.
    fail_publication(pipe, run_id)
    reports = pipe.verify(run_id)
    manifest = pipe.load(run_id)[0]
    assert manifest["runtime"] == generated["runtime"]
    assert manifest["verification"]["runtime"]["lock_check"]["mismatches"]
    assert reports["G2"]["G2-15"]["status"] == "FAIL"
    assert manifest["validation"]["G2"] == "FAIL"
    fail_publication(pipe, run_id)
    monkeypatch.setattr(pm.metadata, "version", original)
    # Restoring the runtime does not restore the now failed verification.
    fail_publication(pipe, run_id)
    assert pipe.verify(run_id)["G2"]["G2-15"]["status"] == "PASS"
    assert pipe.publish(run_id)["run_id"] == run_id


def test_f03_historical_pointer_not_rebound_to_later_failed_runtime(pipe, monkeypatch):
    run_id, pointer, before = create_current_release(pipe)
    original = pm.metadata.version
    monkeypatch.setattr(pm.metadata, "version",
                        lambda name: "0.0.0" if name.lower() == "streamlit" else original(name))
    assert pipe.verify(run_id)["G2"]["G2-15"]["status"] == "FAIL"
    assert pm.validate_release_pointer(pipe.root, pointer) == pointer
    assert (pipe.root / "data/published/current_release.json").read_bytes() == before


@pytest.mark.parametrize("asset", ["parquet", "duckdb-canonical", "duckdb-published"])
def test_f04_same_values_different_precision_rejected(pipe, asset):
    _, _, previous = create_current_release(pipe)
    run_id, manifest, staging = create_run(pipe, seed=43)
    if asset == "parquet":
        import pyarrow as pa
        import pyarrow.parquet as pq
        path = staging / "fact_transactions.parquet"
        table = pq.read_table(path)
        index = table.schema.get_field_index("units")
        changed = table.set_column(index, "units", table["units"].cast(pa.decimal128(38, 4)))
        assert table["units"].to_pylist() == changed["units"].to_pylist()
        pq.write_table(changed, path)
    else:
        import duckdb
        con = duckdb.connect(str(staging / "foundation.duckdb"))
        try:
            if asset == "duckdb-canonical":
                con.execute("DROP VIEW published.fact_transactions")
                # Rebuild just the canonical table with the altered precision, preserving values.
                con.execute("CREATE TABLE canonical.changed AS SELECT * REPLACE "
                            "(CAST(units AS DECIMAL(38,4)) AS units) FROM canonical.fact_transactions")
                con.execute("DROP TABLE canonical.fact_transactions")
                con.execute("ALTER TABLE canonical.changed RENAME TO fact_transactions")
                con.execute("CREATE VIEW published.fact_transactions AS SELECT * FROM canonical.fact_transactions")
            else:
                con.execute("CREATE OR REPLACE VIEW published.fact_transactions AS SELECT * REPLACE "
                            "(CAST(units AS DECIMAL(38,4)) AS units) FROM canonical.fact_transactions")
        finally:
            con.close()
    assert any("expected" in e for e in foundation._storage_errors(staging, manifest))
    fail_publication(pipe, run_id)
    assert (pipe.root / "data/published/current_release.json").read_bytes() == previous


def _g2_checks(composite):
    checks = {key: {"status": "PASS", "violations": 0}
              for key in foundation.GATE_REGISTRY["G2"]}
    return foundation.annotate(checks, composite, FIXTURE_VERSION)


@pytest.mark.parametrize("check,field,value,composite", [
    ("G2-01", "verification_scope", "WRONG", False),
    ("G2-01", "evidence_type", "ARTIFACT_INSPECTION", False),
    ("G2-11", "fixture_version", "WRONG", False),
    ("G2-10", "fixture_version", FIXTURE_VERSION, False),
    ("G2-12", "verification_scope", "COMPOSITE", False),
    ("G2-13", "verification_scope", "ENGINE_PROPERTY", True),
    ("G2-13", "evidence_type", "CONTROLLED_FIXTURE", True),
])
def test_f05_existing_g2_metadata_contract(check, field, value, composite):
    checks = _g2_checks(composite)
    assert foundation.validate_gate_checks(checks, "G2", composite=composite) == "PASS"
    checks[check][field] = value
    assert foundation.gate_status(checks, "G2", composite=composite) == "FAIL"


def test_f05_invalid_metadata_cannot_publish_even_with_matching_fingerprint(pipe):
    run_id, manifest, _ = create_run(pipe)
    root = pipe.root / "experiments/results" / run_id
    report_path = root / manifest["verification"]["report_paths"]["G2"]
    report = json.loads(report_path.read_bytes())
    report["checks"]["G2-12"]["verification_scope"] = "WRONG"
    pm.write_json(report_path, report)
    pm.write_json(root / "G2.json", report)
    import hashlib
    manifest["verification"]["report_fingerprints"]["G2"] = hashlib.sha256(report_path.read_bytes()).hexdigest()
    pm.write_json(pipe.manifest_path(run_id), manifest)
    with pytest.raises(publication.PublicationError, match="metadata contradicts"):
        pipe.publish(run_id)
