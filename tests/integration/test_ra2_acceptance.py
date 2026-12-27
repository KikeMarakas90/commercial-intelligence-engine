"""CIE-RA-002 acceptance controls. All storage cases use real DuckDB and Parquet."""
import json
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT
from cie import __main__ as cli
from cie.orchestration import pipeline as pipeline_module
from cie.orchestration import publication
from cie.orchestration.pipeline import FoundationPipeline
from cie.storage import duckdb as store
from cie.validation import foundation


@pytest.fixture
def pipe(tmp_path):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    defaults = tmp_path / "config" / "defaults.yaml"
    defaults.write_text(defaults.read_text(encoding="utf-8")
                        .replace("customers: 500", "customers: 30")
                        .replace('"2025-12-31"', '"2023-03-31"'), encoding="utf-8")
    assert store.available(), "RA-002 storage acceptance requires real DuckDB and PyArrow"
    return FoundationPipeline(tmp_path, tmp_path / "config")


def passed_checks(gate):
    return {
        check_id: {
            "status": "PASS", "violations": 0,
            **({"check_id": check_id, "verification_scope": "RUN", "fixture_version": "test",
                "evidence_type": "INDEPENDENT_REGENERATION"} if gate == "G2" else {}),
        }
        for check_id in foundation.GATE_REGISTRY[gate]
    }


def create_run(pipe, *, scenario="S00", seed=42, publish=False):
    run_id = pipe.run(scenario, seed, publish=publish)
    manifest, _, staging = pipe.load(run_id)
    assert manifest["verification"]["status"] == "COMPLETE"
    assert manifest["storage_backend"] == "PARQUET_DUCKDB"
    return run_id, manifest, staging


def create_current_release(pipe):
    run_id, manifest, _ = create_run(pipe, publish=True)
    pointer = pipe.root / "data" / "published" / "current_release.json"
    assert pointer.is_file()
    assert manifest["publication_status"] == "PUBLISHED"
    return run_id, json.loads(pointer.read_text(encoding="utf-8")), pointer.read_bytes()


def fail_publication(pipe, run_id):
    with pytest.raises((publication.PublicationError, pipeline_module.EvidenceError)):
        pipe.publish(run_id)


def test_ra2_t01_exact_gate_registries_aggregate_pass():
    assert foundation.validate_gate_checks(passed_checks("G1"), "G1") == "PASS"
    assert foundation.validate_gate_checks(passed_checks("G2"), "G2") == "PASS"


@pytest.mark.parametrize("checks,gate", [
    ({}, "G1"),
    ({key: value for key, value in passed_checks("G1").items() if key != "G1-20"}, "G1"),
])
def test_ra2_t02_empty_and_partial_registries_never_pass(checks, gate):
    assert foundation.gate_status(checks, gate) != "PASS"


@pytest.mark.parametrize("variant", [
    "missing", "extra", "duplicate-json-key", "inconsistent-check-id",
])
def test_ra2_t03_missing_extra_and_duplicate_ids_rejected(variant):
    checks = passed_checks("G1")
    if variant == "missing":
        checks.pop("G1-01")
    elif variant == "extra":
        checks["G1-99"] = {"status": "PASS", "violations": 0}
    elif variant == "duplicate-json-key":
        with pytest.raises(ValueError, match="duplicate JSON key"):
            pipeline_module.strict_json_loads('{"checks":{"G1-01":{},"G1-01":{}}}', "test report")
        return
    else:
        checks = passed_checks("G2")
        checks["G2-01"]["check_id"] = "G2-02"
        assert foundation.gate_status(checks, "G2") != "PASS"
        return
    assert foundation.gate_status(checks, "G1") != "PASS"


@pytest.mark.parametrize("status,violations", [
    ("FAIL", 1), ("NOT_EXECUTED", None), ("UNKNOWN", 0), ("PASS", -1),
    ("PASS", 1), (["PASS"], 0), ("PASS", True),
])
def test_ra2_t04_statuses_and_counts_fail_closed(status, violations):
    checks = passed_checks("G1")
    checks["G1-01"].update(status=status, violations=violations)
    assert foundation.gate_status(checks, "G1") != "PASS"


def test_ra2_t05_manifest_shape_and_ft023_rejection(pipe):
    run_id, _, _ = create_run(pipe)
    manifest_path = pipe.manifest_path(run_id)
    original = manifest_path.read_bytes()
    manifest = json.loads(original)
    del manifest["validation"]["G1"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    try:
        fail_publication(pipe, run_id)
        assert not (pipe.root / "data/published/current_release.json").exists()
    finally:
        manifest_path.write_bytes(original)
    with pytest.raises(ValueError, match="duplicate JSON key"):
        pipeline_module.strict_json_loads('{"run_id":"RUN-a","run_id":"RUN-b"}', "manifest")
    for broken in ({"G1": "PASS"}, "PASS"):
        manifest = json.loads(original)
        manifest["validation"] = broken
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        fail_publication(pipe, run_id)
        assert not (pipe.root / "data/published/current_release.json").exists()
        manifest_path.write_bytes(original)
    manifest = json.loads(original)
    manifest["validation"]["G2"] = "NOT_EXECUTED"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    try:
        fail_publication(pipe, run_id)
        assert not (pipe.root / "data/published/current_release.json").exists()
    finally:
        manifest_path.write_bytes(original)


@pytest.mark.parametrize("variant", ["missing", "malformed", "swapped", "modified", "incomplete"])
def test_ra2_t06_missing_malformed_swapped_or_changed_reports_rejected(pipe, variant):
    run_id, manifest, _ = create_run(pipe)
    results = pipe.root / "experiments/results" / run_id
    report_paths = manifest["verification"]["report_paths"]
    g1 = results / report_paths["G1"]
    g2 = results / report_paths["G2"]
    alias_g1, alias_g2 = results / "G1.json", results / "G2.json"
    originals = {path: path.read_bytes() for path in (g1, g2, alias_g1, alias_g2)}
    try:
        if variant == "missing":
            g1.unlink()
        elif variant == "malformed":
            g1.write_text("{", encoding="utf-8")
            alias_g1.write_text("{", encoding="utf-8")
        elif variant == "swapped":
            g1.write_bytes(originals[g2])
            g2.write_bytes(originals[g1])
            alias_g1.write_bytes(originals[alias_g2])
            alias_g2.write_bytes(originals[alias_g1])
        elif variant == "incomplete":
            report = json.loads(originals[g1])
            report["checks"].pop("G1-20")
            payload = (json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()
            g1.write_bytes(payload)
            alias_g1.write_bytes(payload)
            manifest_path = pipe.manifest_path(run_id)
            changed_manifest = json.loads(manifest_path.read_bytes())
            changed_manifest["verification"]["report_fingerprints"]["G1"] = hashlib.sha256(payload).hexdigest()
            pipeline_module.write_json(manifest_path, changed_manifest)
        else:
            g1.write_bytes(originals[g1] + b" ")
            alias_g1.write_bytes(originals[alias_g1] + b" ")
        fail_publication(pipe, run_id)
        assert not (pipe.root / "data/published/current_release.json").exists()
    finally:
        for path, content in originals.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)


@pytest.mark.parametrize("variant", ["summary", "attempt"])
def test_ra2_t07_summary_discrepancy_and_stale_attempt_rejected(pipe, variant):
    run_id, manifest, _ = create_run(pipe)
    path = pipe.manifest_path(run_id)
    original = path.read_bytes()
    changed = json.loads(original)
    if variant == "summary":
        changed["validation"]["G1"] = "FAIL"
    else:
        changed["verification"]["attempt_id"] = "00000000-0000-0000-0000-000000000000"
    path.write_text(json.dumps(changed), encoding="utf-8")
    try:
        fail_publication(pipe, run_id)
        assert not (pipe.root / "data/published/current_release.json").exists()
    finally:
        path.write_bytes(original)


@pytest.mark.parametrize("variant", ["identity", "table-hash", "table-registry", "row-count", "config", "truth", "lock"])
def test_ra2_t08_identity_config_truth_lock_and_manifest_tampering_rejected(pipe, variant):
    run_id, manifest, _ = create_run(pipe)
    if variant in {"identity", "table-hash", "table-registry", "row-count"}:
        path = pipe.manifest_path(run_id)
        raw = path.read_bytes()
        changed = json.loads(raw)
        if variant == "identity":
            changed["dataset_hash"] = "0" * 64
        elif variant == "table-hash":
            changed["table_hashes"]["dim_product"] = "0" * 64
        elif variant == "table-registry":
            changed["table_hashes"].pop("dim_product")
        else:
            changed["row_counts"]["dim_product"] += 1
        path.write_text(json.dumps(changed), encoding="utf-8")
        try:
            fail_publication(pipe, run_id)
        finally:
            path.write_bytes(raw)
    elif variant == "config":
        path = pipe.root / "experiments/results" / run_id / "resolved_config.json"
        raw = path.read_bytes()
        changed = json.loads(raw)
        changed["population"]["customers"] += 1
        path.write_text(json.dumps(changed), encoding="utf-8")
        try:
            fail_publication(pipe, run_id)
        finally:
            path.write_bytes(raw)
    elif variant == "truth":
        path = pipe.root / "experiments/ground_truth" / f"{run_id}.json"
        raw = path.read_bytes()
        path.write_text("{}", encoding="utf-8")
        try:
            fail_publication(pipe, run_id)
        finally:
            path.write_bytes(raw)
    else:
        path = pipe.root / "requirements.lock"
        path.write_bytes((ROOT / "requirements.lock").read_bytes() + b"\n# changed lock\n")
        try:
            fail_publication(pipe, run_id)
        finally:
            path.unlink(missing_ok=True)
    assert not (pipe.root / "data/published/current_release.json").exists()


@pytest.mark.parametrize("variant", ["deleted", "modified"])
def test_ra2_t09_jsonl_deleted_or_modified_after_verification(pipe, variant):
    run_id, manifest, staging = create_run(pipe)
    path = staging / "dim_product.canon.jsonl"
    original = path.read_bytes()
    if variant == "deleted":
        path.unlink()
    else:
        path.write_bytes(original[:-1])
    try:
        fail_publication(pipe, run_id)
        assert not (pipe.root / "data/published/current_release.json").exists()
    finally:
        path.write_bytes(original)


def test_ra2_t10_missing_parquet_preserves_previous_pointer(pipe):
    _, _, before = create_current_release(pipe)
    candidate, _, staging = create_run(pipe, seed=43)
    (staging / "dim_product.parquet").unlink()
    fail_publication(pipe, candidate)
    assert (pipe.root / "data/published/current_release.json").read_bytes() == before


@pytest.mark.parametrize("variant", ["corrupt", "valid-different-data"])
def test_ra2_t11_corrupt_or_logically_changed_parquet_rejected(pipe, variant):
    _, _, before = create_current_release(pipe)
    candidate, _, staging = create_run(pipe, seed=43)
    path = staging / "dim_product.parquet"
    if variant == "corrupt":
        path.write_bytes(b"not parquet")
    else:
        import pyarrow as pa
        import pyarrow.parquet as pq
        table = pq.read_table(path)
        values = table.column("product_name").to_pylist()
        values[0] = values[0] + " altered"
        index = table.schema.get_field_index("product_name")
        table = table.set_column(index, "product_name", pa.array(values, type=table.schema.field(index).type))
        pq.write_table(table, path)
    fail_publication(pipe, candidate)
    assert (pipe.root / "data/published/current_release.json").read_bytes() == before


@pytest.mark.parametrize("variant", ["missing", "corrupt"])
def test_ra2_t12_missing_or_corrupt_duckdb_rejected(pipe, variant):
    _, _, before = create_current_release(pipe)
    candidate, _, staging = create_run(pipe, seed=43)
    path = staging / "foundation.duckdb"
    if variant == "missing":
        path.unlink()
    else:
        path.write_bytes(b"corrupt database")
    fail_publication(pipe, candidate)
    assert (pipe.root / "data/published/current_release.json").read_bytes() == before


@pytest.mark.parametrize("variant", ["changed-row", "dataset-id", "missing-view", "divergent-view"])
def test_ra2_t13_duckdb_rows_identity_and_published_views_rejected(pipe, variant):
    _, _, before = create_current_release(pipe)
    candidate, _, staging = create_run(pipe, seed=43)
    import duckdb
    db = duckdb.connect(str(staging / "foundation.duckdb"))
    try:
        if variant == "changed-row":
            db.execute("UPDATE canonical.dim_product SET product_name = 'changed' WHERE product_id = 'PRD-0001'")
        elif variant == "dataset-id":
            db.execute("UPDATE canonical.dim_dataset SET dataset_id = 'DS-" + "0" * 64 + "'")
        elif variant == "missing-view":
            db.execute("DROP VIEW published.dim_product")
        else:
            db.execute("DROP VIEW published.dim_product")
            db.execute(
                "CREATE VIEW published.dim_product AS SELECT dataset_id, product_id, "
                "'divergent' AS product_name, category_id, uom_code FROM canonical.dim_product")
    finally:
        db.close()
    fail_publication(pipe, candidate)
    assert (pipe.root / "data/published/current_release.json").read_bytes() == before


@pytest.mark.parametrize("variant", [
    "valid-reuse", "missing-existing-parquet", "corrupt-existing-duckdb", "missing-existing-view",
])
def test_ra2_t14_existing_dataset_reuse_is_verified_and_never_overwritten(pipe, variant):
    run_id, manifest, staging = create_run(pipe, publish=True)
    target = pipe.root / "data/canonical" / manifest["dataset_id"]
    parquet_path = target / "dim_product.parquet"
    before_file = parquet_path.read_bytes()
    before_pointer = (pipe.root / "data/published/current_release.json").read_bytes()
    if variant == "corrupt-existing-duckdb":
        (target / "foundation.duckdb").write_bytes(b"corrupt existing DuckDB file")
        fail_publication(pipe, run_id)
        assert (target / "foundation.duckdb").read_bytes() == b"corrupt existing DuckDB file"
        assert (pipe.root / "data/published/current_release.json").read_bytes() == before_pointer
    elif variant == "missing-existing-parquet":
        parquet_path.unlink()
        fail_publication(pipe, run_id)
        assert not parquet_path.exists()
        assert (pipe.root / "data/published/current_release.json").read_bytes() == before_pointer
    elif variant == "missing-existing-view":
        import duckdb
        db = duckdb.connect(str(target / "foundation.duckdb"))
        db.execute("DROP VIEW published.dim_product")
        db.close()
        fail_publication(pipe, run_id)
        assert (pipe.root / "data/published/current_release.json").read_bytes() == before_pointer
    else:
        second, _, _ = create_run(pipe)
        new_pointer = pipe.publish(second)
        assert new_pointer["run_id"] == second
        assert new_pointer["release_id"].encode() not in before_pointer
        assert new_pointer["dataset_id"] == manifest["dataset_id"]
        assert parquet_path.read_bytes() == before_file


@pytest.mark.parametrize("variant", ["partial-copy", "storage-unavailable"])
def test_ra2_t15_partial_temp_copy_or_missing_storage_never_advances_pointer(
        pipe, monkeypatch, variant):
    _, _, before = create_current_release(pipe)
    candidate, _, _ = create_run(pipe, seed=43)
    if variant == "partial-copy":
        def partial_copy(src, dst):
            Path(dst).mkdir(parents=True)
            (Path(dst) / "partial").write_text("partial", encoding="utf-8")
            raise OSError("injected interrupted copy")
        monkeypatch.setattr(publication.shutil, "copytree", partial_copy)
    else:
        monkeypatch.setattr(store, "available", lambda: False)
    fail_publication(pipe, candidate)
    assert (pipe.root / "data/published/current_release.json").read_bytes() == before
    assert not list((pipe.root / "data/canonical").glob(".tmp-*"))


@pytest.mark.parametrize("variant", ["missing-parquet", "malformed-jsonl", "regeneration-error"])
def test_ra2_t16_failed_reverify_invalidates_prior_pass_and_preserves_release(
        pipe, monkeypatch, variant):
    run_id, _, staging = create_run(pipe, publish=True)
    pointer_path = pipe.root / "data/published/current_release.json"
    before = pointer_path.read_bytes()
    canonical = staging / "dim_product.canon.jsonl"
    canonical_original = canonical.read_bytes()
    parquet = staging / "dim_product.parquet"
    parquet_original = parquet.read_bytes()
    if variant == "missing-parquet":
        parquet.unlink()
    elif variant == "malformed-jsonl":
        canonical.write_bytes(b"{malformed\n")
    else:
        monkeypatch.setattr(foundation, "regenerate", lambda _cfg: (_ for _ in ()).throw(
            RuntimeError("injected regeneration failure")))
    if variant == "malformed-jsonl":
        with pytest.raises(pipeline_module.VerificationError):
            pipe.verify(run_id)
        reports = None
    elif variant == "regeneration-error":
        with pytest.raises(pipeline_module.VerificationError):
            pipe.verify(run_id)
        reports = None
    else:
        reports = pipe.verify(run_id)
    manifest, _, _ = pipe.load(run_id)
    assert manifest["verification"]["status"] != "COMPLETE" or (
        manifest["validation"]["G1"] != "PASS" and manifest["validation"]["G2"] != "PASS")
    assert manifest["validation"]["G1"] != "PASS"
    assert manifest["validation"]["G2"] != "PASS"
    if reports is not None:
        assert reports["G1"]["G1-17"]["status"] != "PASS"
        assert reports["G2"]["G2-14"]["status"] != "PASS"
    assert manifest["publication_status"] == "PUBLISHED"
    assert manifest["completed_at"] is None or reports is not None
    assert pointer_path.read_bytes() == before
    # The historical release proof survives a later failed attempt.
    assert pipeline_module.validate_release_pointer(pipe.root, json.loads(before))
    canonical.write_bytes(canonical_original)
    if parquet.exists():
        parquet.write_bytes(parquet_original)


@pytest.mark.parametrize("fault,prior_release", [
    ("evidence-write", False), ("evidence-write", True),
    ("invalidation-write", False), ("invalidation-write", True),
    ("copy", False), ("copy", True), ("pointer", False), ("pointer", True),
    ("promotion", False), ("promotion", True),
])
def test_ra2_t17_precommit_faults_never_advance_or_create_pointer(
        pipe, monkeypatch, fault, prior_release):
    pointer_path = pipe.root / "data/published/current_release.json"
    before = None
    if prior_release:
        _, _, before = create_current_release(pipe)
    candidate, _, _ = create_run(pipe, seed=43 if prior_release else 42)
    if fault == "evidence-write":
        original = pipeline_module.write_json
        def fail_report(path, obj):
            if Path(path).name == "G1.json":
                raise OSError("injected report write failure")
            return original(path, obj)
        monkeypatch.setattr(pipeline_module, "write_json", fail_report)
        with pytest.raises(pipeline_module.VerificationError):
            pipe.verify(candidate)
        manifest, _, _ = pipe.load(candidate)
        assert manifest["verification"]["status"] == "FAILED"
        assert set(manifest["verification"]["report_fingerprints"]) == set()
    elif fault == "invalidation-write":
        original = pipeline_module.write_json
        def fail_invalidation(path, obj):
            if Path(path) == pipe.manifest_path(candidate) and obj.get("verification", {}).get("status") == "IN_PROGRESS":
                raise OSError("injected invalidation write failure")
            return original(path, obj)
        monkeypatch.setattr(pipeline_module, "write_json", fail_invalidation)
        with pytest.raises(pipeline_module.EvidenceWriteError):
            pipe.verify(candidate)
    elif fault == "copy":
        original = publication.shutil.copytree
        def fail_copy(src, dst):
            Path(dst).mkdir(parents=True)
            raise OSError("injected copy failure")
        monkeypatch.setattr(publication.shutil, "copytree", fail_copy)
        fail_publication(pipe, candidate)
    else:
        original_replace = publication.os.replace
        def fail_pointer_replace(src, dst):
            wanted = ("current_release.json" if fault == "pointer"
                      else pipe.load(candidate)[0]["dataset_id"])
            if Path(dst).name == wanted:
                raise OSError("injected pointer replacement failure")
            return original_replace(src, dst)
        monkeypatch.setattr(publication.os, "replace", fail_pointer_replace)
        fail_publication(pipe, candidate)
    if before is None:
        assert not pointer_path.exists()
    else:
        assert pointer_path.read_bytes() == before


def test_ra2_t18_postcommit_bookkeeping_failure_is_recoverable(pipe, monkeypatch):
    candidate, _, _ = create_run(pipe)
    pointer_path = pipe.root / "data/published/current_release.json"
    original_write = pipeline_module.write_json
    def fail_manifest(path, obj):
        if Path(path) == pipe.manifest_path(candidate) and obj.get("publication_outcome") == "COMMITTED":
            raise OSError("injected final manifest failure")
        return original_write(path, obj)
    monkeypatch.setattr(pipeline_module, "write_json", fail_manifest)
    with pytest.raises(publication.PostCommitBookkeepingError) as error:
        pipe.publish(candidate)
    assert error.value.committed is True
    pointer_before_retry = pointer_path.read_bytes()
    pointer = json.loads(pointer_before_retry)
    assert pointer["run_id"] == candidate
    manifest, _, _ = pipe.load(candidate)
    assert manifest["publication_status"] == "NOT_PUBLISHED"
    monkeypatch.setattr(pipeline_module, "write_json", original_write)
    recovered = pipe.publish(candidate)
    assert recovered == pointer
    assert pointer_path.read_bytes() == pointer_before_retry
    assert pipe.load(candidate)[0]["publication_outcome"] == "COMMITTED"


def test_ra2_t19_cli_exit_codes_for_reject_verify_and_bad_config(pipe, monkeypatch, capsys):
    import cie.orchestration.pipeline as pipeline_mod
    original_publish = pipeline_mod.publication.publish
    def reject(*args, **kwargs):
        raise publication.PublicationError("injected boundary rejection")
    monkeypatch.setattr(pipeline_mod.publication, "publish", reject)
    rc = cli.main(["--root", str(pipe.root), "run", "--scenario", "S00", "--seed", "42"])
    assert rc == 1
    assert json.loads(capsys.readouterr().out)["publication_outcome"] == "REJECTED"
    monkeypatch.setattr(pipeline_mod.publication, "publish", original_publish)

    cli_pipe = FoundationPipeline(pipe.root, ROOT / "config")
    run_id, _, _ = create_run(cli_pipe, seed=43)
    assert cli.main(["--root", str(pipe.root), "verify", "--run-id", run_id]) == 0
    assert not (pipe.root / "data/published/current_release.json").exists()
    assert cli.main(["--root", str(pipe.root), "run", "--scenario", "does-not-exist"]) == 3


def test_ra2_t19_legacy_pointer_stays_readable_and_is_not_reported_as_verified(pipe, capsys):
    pointer = pipe.root / "data/published/current_release.json"
    pointer.parent.mkdir(parents=True)
    legacy = json.dumps({"release_id": "REL-x", "run_id": "RUN-x", "dataset_id": "DS-x"})
    pointer.write_text(legacy, encoding="utf-8")
    assert cli.main(["--root", str(pipe.root), "releases"]) == 2
    captured = capsys.readouterr()
    assert captured.out.strip() == legacy and "LEGACY_UNBOUND" in captured.err
    assert pointer.read_text(encoding="utf-8") == legacy
    assert cli.main(["--root", str(pipe.root), "verify", "--run-id",
                     "RUN-00000000-0000-0000-0000-000000000000"]) == 3


def test_ra2_t20_retry_and_readonly_release_lineage_after_reverify(pipe):
    run_id, _, staging = create_run(pipe, publish=True)
    pointer_path = pipe.root / "data/published/current_release.json"
    before = pointer_path.read_bytes()
    (staging / "dim_product.parquet").unlink()
    failed = pipe.verify(run_id)
    assert failed["G1"]["G1-17"]["status"] != "PASS"
    (staging / "dim_product.parquet").write_bytes(
        (pipe.root / "data/canonical" / pipe.load(run_id)[0]["dataset_id"] / "dim_product.parquet").read_bytes())
    reports = pipe.verify(run_id)
    assert all(pipe.load(run_id)[0]["validation"][g] == "PASS" for g in ("G1", "G2"))
    assert all(all(item["status"] == "PASS" for item in reports[g].values()) for g in ("G1", "G2"))
    # The current release still points to its immutable first verification evidence.
    pointer = json.loads(pointer_path.read_bytes())
    assert pointer_path.read_bytes() == before
    assert pipeline_module.validate_release_pointer(pipe.root, pointer) == pointer
    rows = __import__("cie.consumption", fromlist=["read_published"]).read_published(
        pipe.root, "fact_transactions", 10)
    assert len(rows) == 10 and rows[0]["dataset_id"] == pointer["dataset_id"]
    script = subprocess.run(
        [sys.executable, "-m", "cie", "--root", str(pipe.root), "releases"],
        cwd=ROOT, capture_output=True, text=True, check=False)
    assert script.returncode == 0, script.stderr
    assert json.loads(script.stdout)["run_id"] == run_id


def test_ra2_t22_t23_t24_full_scenarios_repeat_and_consumer_views(pipe):
    full = FoundationPipeline(pipe.root / "full-scenarios", ROOT / "config")
    expected = {
        "S00": (20785, "c3a3401129bedb30e445e404779799266a861fc97eff9128a122affe474e6cf1"),
        "S01": (20785, "7951f81b7c41351b897928f73204d18f8e88d508e7c77bbbddf10196c1f0a7bc"),
        "S02": (19544, "a6fa5a05f504a7b022305777da244bdd7e0c9e464012f6ad61a3000a3122df4d"),
        "S03": (20785, "805497c7248919712176ca9a28604bad9bb85e4f2573e85b2eeb95580c86cd3d"),
        "S08-A": (21437, "4f52454eee6691fcc8d740771c145ea5d2dfd54576ea49a654216c4381614e33"),
    }
    first_s00 = None
    for scenario, (count, digest) in expected.items():
        run_id, manifest, _ = create_run(full, scenario=scenario, publish=True)
        if scenario == "S00":
            first_s00 = manifest
        assert manifest["dataset_hash"] == digest
        assert manifest["dataset_id"] == "DS-" + digest
        assert manifest["row_counts"]["fact_transactions"] == count
        passed = [c for gate in ("G1", "G2") for c in json.loads(
            (full.root / "experiments/results" / run_id / f"{gate}.json").read_text())["checks"].values()
            if c["status"] == "PASS"]
        assert len(passed) == 35
        assert manifest["validation"]["G1"] == manifest["validation"]["G2"] == "PASS"
        assert all(len(manifest["table_hashes"][t]) == 64 for t in manifest["table_hashes"])
        if scenario == "S08-A":
            assert manifest["run_id"] == run_id

    repeated_process = subprocess.run(
        [sys.executable, "-m", "cie", "--root", str(full.root),
         "run", "--scenario", "S00", "--seed", "42"],
        cwd=ROOT, capture_output=True, text=True, check=False)
    assert repeated_process.returncode == 0, repeated_process.stderr + repeated_process.stdout
    repeated_summary = json.loads(repeated_process.stdout)
    repeated_id = repeated_summary["run_id"]
    repeated = full.load(repeated_id)[0]
    assert repeated["run_id"] != first_s00["run_id"]
    for key in ("dataset_id", "dataset_hash", "table_hashes", "config_hash", "ground_truth_hash"):
        assert repeated[key] == first_s00[key]
    pointer_path = full.root / "data/published/current_release.json"
    pointer = json.loads(pointer_path.read_bytes())
    assert pointer["run_id"] == repeated_id
    assert pipeline_module.validate_release_pointer(full.root, pointer) == pointer
    db_path = full.root / "data/canonical" / repeated["dataset_id"] / "foundation.duckdb"
    import hashlib
    db_digest = hashlib.sha256(db_path.read_bytes()).hexdigest()
    pointer_before_query = pointer_path.read_bytes()
    from cie import consumption
    rows = consumption.read_published(full.root, "fact_transactions", 25)
    assert len(rows) == 25
    assert all(row["dataset_id"] == repeated["dataset_id"] for row in rows)
    from cie.storage import hashing
    assert hashing.table_hashes(store.read_published(db_path.parent)) == repeated["table_hashes"]
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == db_digest
    assert pointer_path.read_bytes() == pointer_before_query
    report = json.loads(
        (full.root / "experiments/results" / repeated_id / "G1.json").read_text(encoding="utf-8"))
    assert report["checks"]["G1-17"]["status"] == "PASS"
    g2 = json.loads(
        (full.root / "experiments/results" / repeated_id / "G2.json").read_text(encoding="utf-8"))
    assert g2["checks"]["G2-14"]["status"] == "PASS"
    assert sum(1 for c in report["checks"].values() if c["status"] == "PASS") == 20
    assert sum(1 for c in g2["checks"].values() if c["status"] == "PASS") == 15
