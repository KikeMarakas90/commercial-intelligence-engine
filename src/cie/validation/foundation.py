"""Gates G1 and G2. A check that cannot run is NOT_EXECUTED, never PASS."""
import json
import os
import subprocess
import sys
from pathlib import Path

from ..ingestion.validation import FAIL, PASS, SKIP, check_data, result
from ..storage import duckdb as store
from ..storage import hashing

def annotate(checks: dict, composite: bool, fixture_version: str) -> dict:
    """Scope and evidence type of each G2 result (CIE-IDR-001, D03)."""
    for check_id, entry in checks.items():
        number = int(check_id[-2:])
        fixture = number in (9, 11, 12, 13)
        scope = "ENGINE_PROPERTY" if fixture else "RUN"
        evidence = ("CONTROLLED_FIXTURE" if fixture
                    else "INDEPENDENT_REGENERATION" if number <= 8 else "ARTIFACT_INSPECTION")
        if composite and number in (12, 13):
            scope, evidence = "COMPOSITE", "FIXTURE_AND_FULL_SCALE_BASELINE"
        entry.update(check_id=check_id, verification_scope=scope, evidence_type=evidence,
                     fixture_version=fixture_version if fixture else None)
    return checks


def gate_status(checks: dict) -> str:
    states = {c["status"] for c in checks.values()}
    return FAIL if FAIL in states else SKIP if SKIP in states else PASS


def skipped(reason: str) -> dict:
    return {"status": SKIP, "violations": None, "detail": reason}


def load_candidate(directory: Path, dataset_id: str) -> dict:
    """Reads the persisted canonical payloads back from disk."""
    out = {}
    for name in hashing.TABLES:
        path = directory / f"{name}.canon.jsonl"
        rows = hashing.parse_payload(name, path.read_bytes()) if path.is_file() else []
        out[name] = [{"dataset_id": dataset_id, **r} for r in rows]
    return out


def candidate_intact(directory: Path, manifest: dict) -> list[str]:
    """Names of persisted assets whose bytes differ from the manifest."""
    bad = []
    for name, digest in manifest["table_hashes"].items():
        path = directory / f"{name}.canon.jsonl"
        if not path.is_file() or hashing.sha256(path.read_bytes()) != digest:
            bad.append(name)
    return bad


def _storage_hashes_match(tables_on_disk: dict, manifest: dict, dataset_id: str) -> bool:
    ids_ok = all(r["dataset_id"] == dataset_id for rows in tables_on_disk.values() for r in rows)
    return ids_ok and hashing.table_hashes(tables_on_disk) == manifest["table_hashes"]


def g1(directory: Path, manifest: dict, cfg) -> dict:
    checks = check_data(load_candidate(directory, manifest["dataset_id"]), manifest["dataset_id"], cfg)
    if store.available():
        same = all(_storage_hashes_match(reader(directory), manifest, manifest["dataset_id"])
                   for reader in (store.read_parquet, store.read_duckdb))
        checks["G1-17"] = result(0 if same else 1)
    else:
        checks["G1-17"] = skipped("duckdb/pyarrow not installed")
    provenance = (manifest["config_hash"] == hashing.sha256(hashing.canonical_json(cfg.model_dump(mode="json")))
                  and manifest["dataset_id"] == "DS-" + manifest["dataset_hash"])
    checks["G1-19"] = result(0 if provenance else 1)
    broken = candidate_intact(directory, manifest)
    consistent = hashing.dataset_hash(manifest["table_hashes"]) == manifest["dataset_hash"]
    checks["G1-20"] = result(len(broken) + (not consistent), ",".join(broken))
    return dict(sorted(checks.items()))


def regenerate(cfg) -> dict:
    """Independent regeneration in a fresh interpreter process."""
    src = str(Path(__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": src}
    proc = subprocess.run(
        [sys.executable, "-m", "cie.validation.regenerate"],
        input=json.dumps(cfg.model_dump(mode="json")), capture_output=True, text=True, env=env, check=True)
    return json.loads(proc.stdout)


def g2(directory: Path, manifest: dict, cfg) -> dict:
    other = regenerate(cfg)
    same = lambda a, b: result(0 if a == b else 1)
    hashes = manifest["table_hashes"]
    checks = {
        "G2-01": same(other["resolved_config"], cfg.model_dump(mode="json")),
        "G2-02": same(other["config_hash"], manifest["config_hash"]),
        "G2-03": same(other["table_hashes"]["dim_product"], hashes["dim_product"]),
        "G2-04": same(other["table_hashes"]["dim_customer"], hashes["dim_customer"]),
        "G2-05": result(len(candidate_intact(directory, manifest))
                        + (other["table_hashes"]["fact_transactions"] != hashes["fact_transactions"])),
        "G2-06": same(other["ground_truth_hash"], manifest["ground_truth_hash"]),
        "G2-07": same(other["dataset_id"], manifest["dataset_id"]),
        "G2-08": result(0 if other["run_id"] != manifest["run_id"] else 1),
    }
    from . import fixtures   # deferred: fixtures use the pipeline's compute()
    checks.update(fixtures.run(cfg))
    composite = bool(cfg.scenario.interventions)
    if composite:
        real = fixtures.against_baseline(
            load_candidate(directory, manifest["dataset_id"]), hashes, cfg)
        for check_id, outcome in real.items():
            mechanism = checks[check_id]
            checks[check_id] = result(mechanism["violations"] + outcome["violations"], outcome["detail"])
    else:
        for check_id in ("G2-12", "G2-13"):
            checks[check_id]["detail"] = "fixture only: run has no interventions"
    reordered = {n: rows[::-1] for n, rows in load_candidate(directory, manifest["dataset_id"]).items()}
    checks["G2-10"] = same(hashing.table_hashes(reordered), hashes)
    if store.available():
        checks["G2-14"] = same(hashing.table_hashes(store.read_parquet(directory)), hashes)
    else:
        checks["G2-14"] = skipped("duckdb/pyarrow not installed")
    rt = manifest["runtime"]
    report = rt.get("lock_check") or {"mismatches": ["lock not compared"], "unpinned_direct": []}
    problems = report["mismatches"] + [f"unpinned: {n}" for n in report["unpinned_direct"]]
    problems += [] if rt["python_version"] and manifest["dependency_lock_hash"] else ["runtime not recorded"]
    checks["G2-15"] = result(len(problems), "; ".join(problems))
    return annotate(dict(sorted(checks.items())), composite, fixtures.FIXTURE_VERSION)
