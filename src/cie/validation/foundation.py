"""Gates G1 and G2. A check that cannot run is NOT_EXECUTED, never PASS."""
import json
import os
import subprocess
import sys
from types import MappingProxyType
from pathlib import Path

from ..ingestion.validation import FAIL, PASS, SKIP, check_data, result
from ..storage import duckdb as store
from ..storage import hashing

GATE_REGISTRY = MappingProxyType({
    "G1": tuple(f"G1-{i:02d}" for i in range(1, 21)),
    "G2": tuple(f"G2-{i:02d}" for i in range(1, 16)),
})
GATE_STATUSES = frozenset((PASS, FAIL, SKIP))


class GateRegistryError(ValueError):
    pass


def g2_metadata(check_id: str, composite: bool, fixture_version: str) -> dict:
    """The existing G2 evidence contract (CIE-IDR-001 D03)."""
    number = int(check_id[-2:])
    fixture = number in (9, 11, 12, 13)
    scope = "ENGINE_PROPERTY" if fixture else "RUN"
    evidence = ("CONTROLLED_FIXTURE" if fixture
                else "INDEPENDENT_REGENERATION" if number <= 8 else "ARTIFACT_INSPECTION")
    if composite and number in (12, 13):
        scope, evidence = "COMPOSITE", "FIXTURE_AND_FULL_SCALE_BASELINE"
    return {"check_id": check_id, "verification_scope": scope, "evidence_type": evidence,
            "fixture_version": fixture_version if fixture else None}


def annotate(checks: dict, composite: bool, fixture_version: str) -> dict:
    for check_id, entry in checks.items():
        entry.update(g2_metadata(check_id, composite, fixture_version))
    return checks


def validate_gate_checks(checks: dict, gate: str, *, composite: bool = False) -> str:
    """Validate a supplied report against the immutable mandatory gate registry."""
    if gate not in GATE_REGISTRY:
        raise GateRegistryError(f"unknown gate: {gate}")
    if not isinstance(checks, dict):
        raise GateRegistryError(f"{gate} checks must be an object")
    required = set(GATE_REGISTRY[gate])
    supplied = set(checks)
    missing = sorted(required - supplied)
    unexpected = sorted(supplied - required)
    if missing or unexpected:
        detail = []
        if missing:
            detail.append("missing " + ",".join(missing))
        if unexpected:
            detail.append("unexpected " + ",".join(unexpected))
        raise GateRegistryError(f"{gate} registry mismatch: {'; '.join(detail)}")

    states = set()
    for check_id in GATE_REGISTRY[gate]:
        entry = checks[check_id]
        if not isinstance(entry, dict):
            raise GateRegistryError(f"{check_id} entry must be an object")
        if gate == "G2" and entry.get("check_id") != check_id:
            raise GateRegistryError(f"{check_id} check_id is missing or inconsistent")
        if "check_id" in entry and entry["check_id"] != check_id:
            raise GateRegistryError(f"{check_id} check_id is inconsistent")
        if gate == "G2":
            from .fixtures import FIXTURE_VERSION
            expected = g2_metadata(check_id, composite, FIXTURE_VERSION)
            if any(field not in entry or entry[field] != value for field, value in expected.items()):
                raise GateRegistryError(f"{check_id} evidence metadata contradicts the scenario/check contract")
        status = entry.get("status")
        if not isinstance(status, str) or status not in GATE_STATUSES:
            raise GateRegistryError(f"{check_id} has invalid status: {status!r}")
        violations = entry.get("violations")
        if status == SKIP:
            if violations is not None and (
                    isinstance(violations, bool) or not isinstance(violations, int) or violations < 0):
                raise GateRegistryError(f"{check_id} has invalid violation count")
        elif isinstance(violations, bool) or not isinstance(violations, int) or violations < 0:
            raise GateRegistryError(f"{check_id} has invalid violation count")
        elif status == PASS and violations != 0:
            raise GateRegistryError(f"{check_id} is PASS with nonzero violations")
        states.add(status)

    if FAIL in states:
        return FAIL
    if SKIP in states:
        return SKIP
    return PASS


def gate_status(checks: dict, gate: str, *, composite: bool = False) -> str:
    """Aggregate a complete known gate; malformed input can never aggregate to PASS."""
    try:
        return validate_gate_checks(checks, gate, composite=composite)
    except GateRegistryError:
        return FAIL


def skipped(reason: str) -> dict:
    return {"status": SKIP, "violations": None, "detail": reason}


def load_candidate(directory: Path, dataset_id: str) -> dict:
    """Reads the persisted canonical payloads back from disk."""
    out = {}
    for name in hashing.TABLES:
        path = directory / f"{name}.canon.jsonl"
        if not path.is_file():
            raise FileNotFoundError(path)
        rows = hashing.parse_payload(name, path.read_bytes())
        out[name] = [{"dataset_id": dataset_id, **r} for r in rows]
    return out


def candidate_intact(directory: Path, manifest: dict) -> list[str]:
    """Names of persisted assets whose bytes differ from the manifest."""
    bad = []
    expected = manifest.get("table_hashes", {})
    if not isinstance(expected, dict) or set(expected) != set(hashing.TABLES):
        return ["table_hash_registry"]
    for name in hashing.TABLES:
        digest = expected[name]
        path = directory / f"{name}.canon.jsonl"
        try:
            intact = path.is_file() and hashing.sha256(path.read_bytes()) == digest
        except OSError:
            intact = False
        if not intact:
            bad.append(name)
    return bad


def _storage_errors(directory: Path, manifest: dict) -> list[str]:
    """Check the candidate's JSONL, Parquet, canonical DB tables and consumer views."""
    if not store.available():
        return ["DuckDB and PyArrow are required"]
    dataset_id = manifest.get("dataset_id")
    expected_hashes = manifest.get("table_hashes")
    expected_counts = manifest.get("row_counts")
    if not isinstance(expected_hashes, dict) or set(expected_hashes) != set(hashing.TABLES):
        return ["manifest table hash registry is incomplete"]
    if not isinstance(expected_counts, dict) or set(expected_counts) != set(hashing.TABLES):
        return ["manifest row count registry is incomplete"]
    errors = []

    def compare(label: str, tables: dict) -> None:
        if set(tables) != set(hashing.TABLES):
            errors.append(f"{label}: table registry mismatch")
            return
        if any(row.get("dataset_id") != dataset_id
               for rows in tables.values() for row in rows):
            errors.append(f"{label}: dataset_id mismatch")
        counts = {name: len(tables[name]) for name in hashing.TABLES}
        if counts != expected_counts:
            errors.append(f"{label}: row counts mismatch")
        hashes = hashing.table_hashes(tables)
        if hashes != expected_hashes:
            errors.append(f"{label}: logical table hashes mismatch")
        if hashing.dataset_hash(hashes) != manifest.get("dataset_hash"):
            errors.append(f"{label}: dataset hash mismatch")

    try:
        canonical = load_candidate(directory, dataset_id)
        jsonl_hashes = hashing.table_hashes(canonical)
        for name in hashing.TABLES:
            payload_path = directory / f"{name}.canon.jsonl"
            if hashing.sha256(payload_path.read_bytes()) != expected_hashes[name]:
                errors.append(f"{name}: canonical payload bytes mismatch")
        compare("canonical JSONL", canonical)
        compare("Parquet", store.read_parquet(directory))
        compare("DuckDB canonical", store.read_duckdb(directory))
        compare("DuckDB published views", store.read_published(directory))
        if hashing.dataset_hash(jsonl_hashes) != manifest.get("dataset_hash"):
            errors.append("canonical JSONL: dataset hash mismatch")
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    return errors


def g1(directory: Path, manifest: dict, cfg) -> dict:
    checks = check_data(load_candidate(directory, manifest["dataset_id"]), manifest["dataset_id"], cfg)
    if store.available():
        errors = _storage_errors(directory, manifest)
        checks["G1-17"] = result(len(errors), "; ".join(errors))
    else:
        checks["G1-17"] = skipped("duckdb/pyarrow not installed")
    provenance = (manifest["config_hash"] == hashing.sha256(hashing.canonical_json(cfg.model_dump(mode="json")))
                  and manifest["dataset_id"] == "DS-" + manifest["dataset_hash"])
    checks["G1-19"] = result(0 if provenance else 1)
    broken = candidate_intact(directory, manifest)
    hashes = manifest.get("table_hashes", {})
    consistent = (set(hashes) == set(hashing.TABLES)
                  and hashing.dataset_hash(hashes) == manifest.get("dataset_hash"))
    checks["G1-20"] = result(len(broken) + (not consistent), ",".join(broken))
    return dict(sorted(checks.items()))


def regenerate(cfg) -> dict:
    """Independent regeneration in a fresh interpreter process."""
    src = str(Path(__file__).resolve().parents[2])
    # Preserve the verifier's dependency search path in the fresh interpreter.
    prior_path = os.environ.get("PYTHONPATH")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, (src, prior_path)))}
    proc = subprocess.run(
        [sys.executable, "-m", "cie.validation.regenerate"],
        input=json.dumps(cfg.model_dump(mode="json")), capture_output=True, text=True, env=env, check=True)
    return json.loads(proc.stdout)


def runtime_problems(runtime, phase: str) -> list[str]:
    """Check the existing locked-version evidence for a particular execution."""
    if not isinstance(runtime, dict) or not runtime.get("python_version"):
        return [f"{phase}: runtime not recorded"]
    report = runtime.get("lock_check")
    if not isinstance(report, dict) or any(
            not isinstance(report.get(key), list)
            or any(not isinstance(value, str) for value in report[key])
            for key in ("mismatches", "unpinned_direct")):
        return [f"{phase}: lock not compared"]
    return ([f"{phase}: {problem}" for problem in report["mismatches"]]
            + [f"{phase}: unpinned: {name}" for name in report["unpinned_direct"]])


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
        try:
            parquet = store.read_parquet(directory)
            ids_ok = all(row.get("dataset_id") == manifest["dataset_id"]
                         for rows in parquet.values() for row in rows)
            checks["G2-14"] = same(
                (hashing.table_hashes(parquet), ids_ok),
                (hashes, True))
        except Exception as exc:
            checks["G2-14"] = result(1, f"{type(exc).__name__}: {exc}")
    else:
        checks["G2-14"] = skipped("duckdb/pyarrow not installed")
    problems = runtime_problems(manifest.get("runtime"), "generation")
    problems += runtime_problems(manifest.get("verification", {}).get("runtime"), "verification")
    if not manifest.get("dependency_lock_hash"):
        problems.append("dependency lock hash not recorded")
    checks["G2-15"] = result(len(problems), "; ".join(problems))
    return annotate(dict(sorted(checks.items())), composite, fixtures.FIXTURE_VERSION)
