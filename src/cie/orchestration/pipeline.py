"""Foundation pipeline, steps P01-P10."""
import datetime as dt
import hashlib
import json
import os
import platform
import re
import subprocess
import uuid
from importlib import metadata
from pathlib import Path

from .. import __version__, config
from ..contracts import TABLES
from ..simulation.behavior import generate
from ..simulation.random_streams import STREAM_VERSION
from ..storage import duckdb as store
from ..storage import hashing
from ..validation import foundation
from . import publication

PROJECT_ROOT = Path(__file__).resolve().parents[3]
EVIDENCE_BINDING_VERSION = "1.0"
REPORT_FORMAT_VERSION = "1.0"
_RUN_ID = re.compile(r"^RUN-[0-9a-fA-F-]{36}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n")
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp_path.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def strict_json_loads(payload: str | bytes, source: str = "JSON"):
    def no_duplicate_pairs(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError(f"{source}: duplicate JSON key {key!r}")
            out[key] = value
        return out

    return json.loads(payload, object_pairs_hook=no_duplicate_pairs)


class EvidenceError(RuntimeError):
    def __init__(self, code: str, stage: str, reason: str):
        super().__init__(reason)
        self.code = code
        self.stage = stage
        self.reason = reason


class VerificationError(EvidenceError):
    pass


class EvidenceWriteError(EvidenceError):
    pass


def _safe_run_id(run_id: str) -> bool:
    return isinstance(run_id, str) and bool(_RUN_ID.fullmatch(run_id))


def _required_hash(value) -> bool:
    return isinstance(value, str) and bool(_SHA256.fullmatch(value))


def _effective_lock(root: Path) -> Path:
    root_lock = root / "requirements.lock"
    return root_lock if root_lock.is_file() else PROJECT_ROOT / "requirements.lock"


def _validate_manifest_shape(manifest: dict, requested_run_id: str, completed: bool = True) -> None:
    required = {
        "manifest_version", "run_id", "dataset_id", "engine_version", "scenario_id",
        "scenario_version", "seed", "canonicalization_version", "config_hash",
        "dataset_hash", "table_hashes", "ground_truth_hash", "dependency_lock_hash",
        "row_counts", "runtime", "started_at", "completed_at", "validation",
    }
    if not isinstance(manifest, dict):
        raise EvidenceError("EVIDENCE", "MANIFEST", "manifest must be a JSON object")
    missing = sorted(required - set(manifest))
    if missing:
        raise EvidenceError("EVIDENCE", "MANIFEST", "manifest fields missing: " + ", ".join(missing))
    if not _safe_run_id(requested_run_id) or manifest["run_id"] != requested_run_id:
        raise EvidenceError("EVIDENCE", "MANIFEST", "run_id is unsafe or inconsistent")
    if (not isinstance(manifest["dataset_id"], str)
            or not re.fullmatch(r"DS-[0-9a-f]{64}", manifest["dataset_id"])
            or manifest["dataset_id"] != "DS-" + str(manifest["dataset_hash"])):
        raise EvidenceError("EVIDENCE", "MANIFEST", "dataset identity is malformed or inconsistent")
    if manifest["manifest_version"] != "0.1.0":
        raise EvidenceError("EVIDENCE", "MANIFEST", "unsupported manifest version")
    if manifest["engine_version"] != __version__:
        raise EvidenceError("EVIDENCE", "MANIFEST", "engine version does not match this foundation")
    if manifest["canonicalization_version"] != hashing.CANON_VERSION:
        raise EvidenceError("EVIDENCE", "MANIFEST", "canonicalization version mismatch")
    for key in ("dataset_hash", "config_hash", "ground_truth_hash", "dependency_lock_hash"):
        if not _required_hash(manifest[key]):
            raise EvidenceError("EVIDENCE", "MANIFEST", f"{key} is missing or malformed")
    if (not isinstance(manifest["table_hashes"], dict)
            or set(manifest["table_hashes"]) != set(TABLES)
            or any(not _required_hash(v) for v in manifest["table_hashes"].values())):
        raise EvidenceError("EVIDENCE", "MANIFEST", "table hash registry is missing or malformed")
    if (not isinstance(manifest["row_counts"], dict)
            or set(manifest["row_counts"]) != set(TABLES)
            or any(isinstance(v, bool) or not isinstance(v, int) or v < 0
                   for v in manifest["row_counts"].values())):
        raise EvidenceError("EVIDENCE", "MANIFEST", "row count registry is missing or malformed")
    if not isinstance(manifest["validation"], dict) or any(
            gate not in manifest["validation"] for gate in ("G1", "G2")):
        raise EvidenceError("EVIDENCE", "MANIFEST", "G1/G2 validation summary is missing")
    if not isinstance(manifest["runtime"], dict) or not manifest["runtime"].get("python_version"):
        raise EvidenceError("EVIDENCE", "MANIFEST", "runtime evidence is missing")
    if not completed:
        return
    if not isinstance(manifest["completed_at"], str) or not manifest["completed_at"]:
        raise EvidenceError("EVIDENCE", "MANIFEST", "completed_at is missing")
    try:
        dt.datetime.fromisoformat(manifest["completed_at"])
    except ValueError as exc:
        raise EvidenceError("EVIDENCE", "MANIFEST", "completed_at is malformed") from exc


def _identity_binding(manifest: dict) -> dict:
    keys = (
        "manifest_version", "run_id", "dataset_id", "dataset_hash", "table_hashes",
        "row_counts", "config_hash", "ground_truth_hash", "dependency_lock_hash",
        "engine_version", "canonicalization_version", "completed_at",
    )
    return {key: manifest[key] for key in keys}


def _validate_candidate_identity(
    root: Path, manifest: dict, config_dir: Path, staging: Path, assets: bool = True,
) -> config.Resolved:
    run_id = manifest["run_id"]
    results = root / "experiments" / "results" / run_id
    resolved_path = results / "resolved_config.json"
    if not resolved_path.is_file():
        raise EvidenceError("EVIDENCE", "CONFIG", "resolved configuration is missing")
    try:
        raw_config = strict_json_loads(resolved_path.read_bytes(), str(resolved_path))
        cfg = config.build(raw_config)
        resolved = cfg.model_dump(mode="json")
        expected = config.resolve(config_dir, manifest["scenario_id"], manifest["seed"])
    except Exception as exc:
        raise EvidenceError("EVIDENCE", "CONFIG", f"resolved configuration is invalid: {exc}") from exc
    if resolved != expected.model_dump(mode="json"):
        raise EvidenceError("EVIDENCE", "CONFIG", "resolved configuration differs from current scenario config")
    if hashing.sha256(hashing.canonical_json(resolved)) != manifest["config_hash"]:
        raise EvidenceError("EVIDENCE", "CONFIG", "configuration hash mismatch")

    truth_path = root / "experiments" / "ground_truth" / f"{run_id}.json"
    if not truth_path.is_file():
        raise EvidenceError("EVIDENCE", "GROUND_TRUTH", "run ground truth is missing")
    try:
        truth = strict_json_loads(truth_path.read_bytes(), str(truth_path))
    except Exception as exc:
        raise EvidenceError("EVIDENCE", "GROUND_TRUTH", f"run ground truth is malformed: {exc}") from exc
    if hashing.sha256(hashing.canonical_json(truth)) != manifest["ground_truth_hash"]:
        raise EvidenceError("EVIDENCE", "GROUND_TRUTH", "ground-truth fingerprint mismatch")

    lock_path = _effective_lock(root)
    if not lock_path.is_file():
        raise EvidenceError("EVIDENCE", "DEPENDENCIES", "effective requirements.lock is missing")
    if hashing.sha256(lock_path.read_bytes()) != manifest["dependency_lock_hash"]:
        raise EvidenceError("EVIDENCE", "DEPENDENCIES", "effective requirements.lock hash mismatch")

    if hashing.dataset_hash(manifest["table_hashes"]) != manifest["dataset_hash"]:
        raise EvidenceError("EVIDENCE", "IDENTITY", "dataset hash differs from the table registry")
    if not assets:
        return cfg
    try:
        tables = foundation.load_candidate(staging, manifest["dataset_id"])
        actual_hashes = hashing.table_hashes(tables)
        actual_counts = {name: len(rows) for name, rows in tables.items()}
    except Exception as exc:
        raise EvidenceError("STORAGE", "CANONICAL", f"candidate canonical assets are unreadable: {exc}") from exc
    if actual_hashes != manifest["table_hashes"]:
        raise EvidenceError("STORAGE", "CANONICAL", "candidate table hashes differ from manifest")
    if actual_counts != manifest["row_counts"]:
        raise EvidenceError("STORAGE", "CANONICAL", "candidate row counts differ from manifest")
    actual_dataset_hash = hashing.dataset_hash(actual_hashes)
    if actual_dataset_hash != manifest["dataset_hash"]:
        raise EvidenceError("STORAGE", "CANONICAL", "recomputed dataset hash differs from manifest")
    return cfg


def validate_persisted_evidence(
    root: Path, run_id: str, config_dir: Path | None = None,
) -> tuple[dict, config.Resolved, Path]:
    """Load and verify fresh, bound gate evidence and its candidate identity."""
    root = Path(root)
    path = root / "experiments" / "manifests" / f"{run_id}.json"
    if not _safe_run_id(run_id) or not path.is_file():
        raise EvidenceError("EVIDENCE", "MANIFEST", "unknown or unsafe run_id")
    try:
        manifest = strict_json_loads(path.read_bytes(), str(path))
    except Exception as exc:
        raise EvidenceError("EVIDENCE", "MANIFEST", f"manifest is malformed: {exc}") from exc
    _validate_manifest_shape(manifest, run_id)
    if manifest.get("evidence_binding_version") != EVIDENCE_BINDING_VERSION:
        raise EvidenceError("EVIDENCE", "BINDING", "legacy unbound evidence requires fresh verification")
    verification = manifest.get("verification")
    if (not isinstance(verification, dict)
            or verification.get("status") != "COMPLETE"
            or not _safe_run_id("RUN-" + str(verification.get("attempt_id", "")))
            or not isinstance(verification.get("completed_at"), str)):
        raise EvidenceError("EVIDENCE", "BINDING", "verification attempt is incomplete or malformed")
    staging = root / "data" / "staging" / run_id
    config_dir = Path(config_dir or PROJECT_ROOT / "config")
    cfg = _validate_candidate_identity(root, manifest, config_dir, staging)
    runtime = verification.get("runtime")
    problems = (foundation.runtime_problems(manifest["runtime"], "generation")
                + foundation.runtime_problems(runtime, "verification")
                + foundation.runtime_problems(_runtime(_effective_lock(root)), "publication"))
    if problems:
        raise EvidenceError("EVIDENCE", "DEPENDENCIES", "; ".join(problems))
    binding = _identity_binding(manifest)
    fingerprints = verification.get("report_fingerprints")
    report_paths = verification.get("report_paths")
    if not isinstance(fingerprints, dict) or set(fingerprints) != {"G1", "G2"}:
        raise EvidenceError("EVIDENCE", "REPORT", "gate report fingerprints are incomplete")
    if not isinstance(report_paths, dict) or set(report_paths) != {"G1", "G2"}:
        raise EvidenceError("EVIDENCE", "REPORT", "gate report paths are incomplete")
    for gate in ("G1", "G2"):
        expected_relative = f"verification_attempts/{verification['attempt_id']}/{gate}.json"
        if report_paths[gate] != expected_relative:
            raise EvidenceError("EVIDENCE", "REPORT", f"{gate} report path is unsafe or inconsistent")
        report_path = root / "experiments" / "results" / run_id / expected_relative
        if not report_path.is_file():
            raise EvidenceError("EVIDENCE", "REPORT", f"{gate} report is missing")
        raw = report_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != fingerprints[gate]:
            raise EvidenceError("EVIDENCE", "REPORT", f"{gate} report fingerprint mismatch")
        latest_path = root / "experiments" / "results" / run_id / f"{gate}.json"
        if not latest_path.is_file() or latest_path.read_bytes() != raw:
            raise EvidenceError("EVIDENCE", "REPORT", f"{gate} latest report does not match its bound attempt")
        try:
            report = strict_json_loads(raw, str(report_path))
        except Exception as exc:
            raise EvidenceError("EVIDENCE", "REPORT", f"{gate} report is malformed: {exc}") from exc
        if (not isinstance(report, dict)
                or report.get("report_format_version") != REPORT_FORMAT_VERSION
                or report.get("gate") != gate
                or report.get("run_id") != run_id
                or report.get("verification_attempt_id") != verification["attempt_id"]
                or report.get("binding") != binding
                or report.get("verification_runtime") != runtime):
            raise EvidenceError("EVIDENCE", "BINDING", f"{gate} report is unbound or stale")
        try:
            aggregate = foundation.validate_gate_checks(
                report.get("checks"), gate, composite=bool(cfg.scenario.interventions))
        except foundation.GateRegistryError as exc:
            raise EvidenceError("EVIDENCE", "GATE_REGISTRY", f"{gate} report rejected: {exc}") from exc
        if report.get("status") != aggregate or manifest["validation"].get(gate) != aggregate:
            raise EvidenceError("EVIDENCE", "REPORT", f"{gate} report and manifest summaries disagree")
    storage_errors = foundation._storage_errors(staging, manifest)
    if storage_errors:
        raise EvidenceError("STORAGE", "CANDIDATE", "; ".join(storage_errors))
    return manifest, cfg, staging


def validate_release_pointer(
    root: Path, pointer: dict, config_dir: Path | None = None,
) -> dict:
    """Read-only verification of the current pointer and its immutable evidence lineage."""
    if not isinstance(pointer, dict):
        raise EvidenceError("EVIDENCE", "POINTER", "release pointer must be an object")
    run_id = pointer.get("run_id")
    dataset_id = pointer.get("dataset_id")
    if (not _safe_run_id(run_id) or not isinstance(dataset_id, str)
            or not re.fullmatch(r"DS-[0-9a-f]{64}", dataset_id)
            or pointer.get("validation_status") != "PASS"):
        raise EvidenceError("EVIDENCE", "POINTER", "release pointer identity is malformed")
    root = Path(root)
    manifest_path = root / "experiments" / "manifests" / f"{run_id}.json"
    try:
        manifest = strict_json_loads(manifest_path.read_bytes(), str(manifest_path))
    except Exception as exc:
        raise EvidenceError("EVIDENCE", "MANIFEST", f"release manifest is missing or malformed: {exc}") from exc
    # A later attempt may be failed or newer; the published proof is historical.
    _validate_manifest_shape(manifest, run_id, completed=False)
    if manifest.get("dataset_id") != dataset_id or pointer.get("dataset_hash") != manifest.get("dataset_hash"):
        raise EvidenceError("EVIDENCE", "POINTER", "release pointer and manifest identity disagree")
    attempt_id = pointer.get("verification_attempt_id")
    if not isinstance(attempt_id, str) or not re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", attempt_id):
        raise EvidenceError("EVIDENCE", "POINTER", "release verification attempt is malformed")
    fingerprints = pointer.get("report_fingerprints")
    report_paths = pointer.get("report_paths")
    if (not isinstance(fingerprints, dict) or set(fingerprints) != {"G1", "G2"}
            or not isinstance(report_paths, dict) or set(report_paths) != {"G1", "G2"}):
        raise EvidenceError("EVIDENCE", "POINTER", "release report lineage is incomplete")
    def stable(binding):
        return ({k: v for k, v in binding.items() if k != "completed_at"}
                if isinstance(binding, dict) else None)

    identity = stable(_identity_binding(manifest))
    # Resolve scope from the hash-bound historical config, never from mutable
    # current scenario files or from a report's self-declared scope.
    resolved_path = root / "experiments" / "results" / run_id / "resolved_config.json"
    try:
        cfg = config.build(strict_json_loads(resolved_path.read_bytes(), str(resolved_path)))
        if hashing.sha256(hashing.canonical_json(cfg.model_dump(mode="json"))) != manifest["config_hash"]:
            raise ValueError("configuration hash mismatch")
    except Exception as exc:
        raise EvidenceError("EVIDENCE", "CONFIG", f"published configuration invalid: {exc}") from exc
    historical_runtime = {}
    for gate in ("G1", "G2"):
        expected_relative = f"verification_attempts/{attempt_id}/{gate}.json"
        if report_paths[gate] != expected_relative:
            raise EvidenceError("EVIDENCE", "POINTER", f"{gate} report path is unsafe")
        report_path = root / "experiments" / "results" / run_id / expected_relative
        try:
            raw = report_path.read_bytes()
            report = strict_json_loads(raw, str(report_path))
        except Exception as exc:
            raise EvidenceError("EVIDENCE", "REPORT", f"published {gate} report is missing or malformed: {exc}") from exc
        if hashlib.sha256(raw).hexdigest() != fingerprints[gate]:
            raise EvidenceError("EVIDENCE", "REPORT", f"published {gate} fingerprint mismatch")
        try:
            aggregate = foundation.validate_gate_checks(
                report.get("checks"), gate, composite=bool(cfg.scenario.interventions))
        except (AttributeError, foundation.GateRegistryError) as exc:
            raise EvidenceError("EVIDENCE", "GATE_REGISTRY", f"published {gate} report rejected: {exc}") from exc
        if (report.get("gate") != gate or report.get("run_id") != run_id
                or report.get("report_format_version") != REPORT_FORMAT_VERSION
                or report.get("verification_attempt_id") != attempt_id
                or stable(report.get("binding")) != identity or aggregate != "PASS"
                or report.get("status") != "PASS"):
            raise EvidenceError("EVIDENCE", "REPORT", f"published {gate} evidence is not a bound PASS")
        historical_runtime[gate] = report.get("verification_runtime")
    # Pre-adjustment releases have no per-attempt runtime; keep their immutable
    # historical lineage readable, not eligible for a new publication.
    if any(value is not None for value in historical_runtime.values()):
        if (historical_runtime["G1"] != historical_runtime["G2"]
                or foundation.runtime_problems(historical_runtime["G1"], "verification")):
            raise EvidenceError("EVIDENCE", "DEPENDENCIES", "published runtime evidence is inconsistent")
    target = root / "data" / "canonical" / dataset_id
    storage_errors = foundation._storage_errors(target, manifest)
    if storage_errors:
        raise EvidenceError("STORAGE", "PUBLISHED_TARGET", "; ".join(storage_errors))
    return pointer


def compute(cfg) -> dict:
    """Pure generation + identity (two-stage, spec 11.3). No file system writes."""
    config_hash = hashing.sha256(hashing.canonical_json(cfg.model_dump(mode="json")))
    tables, truth = generate(cfg, config_hash)
    hashes = hashing.table_hashes(tables)
    digest = hashing.dataset_hash(hashes)
    return {"config_hash": config_hash, "tables": tables, "truth": truth, "table_hashes": hashes,
            "dataset_hash": digest, "dataset_id": f"DS-{digest}",
            "ground_truth_hash": hashing.sha256(hashing.canonical_json(truth))}


DIRECT_DEPENDENCIES = ("numpy", "pandas", "pydantic", "PyYAML", "duckdb", "pyarrow", "streamlit")


def lock_report(path: Path) -> dict:
    """Compares every lock line with the installed environment (G2-15)."""
    mismatches, pinned = [], set()
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    for line in (x.strip() for x in lines):
        if not line or line.startswith("#"):
            continue
        name, sep, wanted = line.partition("==")
        if not sep:
            mismatches.append(f"unparsed: {line}")
            continue
        pinned.add(name.lower())
        try:
            installed = metadata.version(name)
        except metadata.PackageNotFoundError:
            installed = None
        if installed != wanted:
            mismatches.append(f"{name}: locked {wanted}, installed {installed}")
    return {"mismatches": mismatches,
            "unpinned_direct": sorted(d for d in DIRECT_DEPENDENCIES if d.lower() not in pinned)}


def _versions() -> dict:
    out = {}
    for name in ("numpy", "pandas", "pydantic", "PyYAML", "duckdb", "pyarrow", "streamlit"):
        try:
            out[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            out[name] = None
    return out


def _runtime(lock: Path) -> dict:
    versions = _versions()
    return {"python_version": platform.python_version(), "numpy_version": versions["numpy"],
            "platform": platform.platform(), "packages": versions,
            "lock_check": lock_report(lock)}


def _git_commit(root: Path):
    try:
        p = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True)
    except OSError:
        return None
    return p.stdout.strip() if p.returncode == 0 else None


class FoundationPipeline:
    def __init__(self, root: Path = PROJECT_ROOT, config_dir: Path | None = None):
        self.root = Path(root)
        self.config_dir = Path(config_dir or PROJECT_ROOT / "config")

    def manifest_path(self, run_id: str) -> Path:
        return self.root / "experiments" / "manifests" / f"{run_id}.json"

    def _read_manifest(self, run_id: str) -> dict:
        path = self.manifest_path(run_id)
        if not _safe_run_id(run_id) or not path.is_file():
            raise config.ConfigError(f"unknown run_id: {run_id}")
        try:
            manifest = strict_json_loads(path.read_bytes(), str(path))
        except Exception as exc:
            raise EvidenceError("EVIDENCE", "MANIFEST", f"manifest is malformed: {exc}") from exc
        if not isinstance(manifest, dict):
            raise EvidenceError("EVIDENCE", "MANIFEST", "manifest must be a JSON object")
        return manifest

    def load(self, run_id: str):
        manifest = self._read_manifest(run_id)
        _validate_manifest_shape(manifest, run_id, completed=False)
        cfg_path = self.root / "experiments" / "results" / run_id / "resolved_config.json"
        try:
            cfg = config.build(strict_json_loads(cfg_path.read_bytes(), str(cfg_path)))
        except Exception as exc:
            raise EvidenceError("EVIDENCE", "CONFIG", f"resolved configuration is unreadable: {exc}") from exc
        return manifest, cfg, self.root / "data" / "staging" / run_id

    def run(self, scenario_id: str, seed: int | None = None, publish: bool = True) -> str:
        started = now()
        cfg = config.resolve(self.config_dir, scenario_id, seed)                      # P01
        run_id = f"RUN-{uuid.uuid4()}"                                                # P02
        staging = self.root / "data" / "staging" / run_id
        results = self.root / "experiments" / "results" / run_id
        staging.mkdir(parents=True)
        built = compute(cfg)                                                          # P03-P05
        for name in TABLES:                                                           # P06
            (staging / f"{name}.canon.jsonl").write_bytes(
                hashing.table_payload(name, built["tables"][name]))
        if store.available():
            store.write(staging, built["tables"], built["dataset_id"])
        write_json(results / "resolved_config.json", cfg.model_dump(mode="json"))
        write_json(self.root / "experiments" / "ground_truth" / f"{run_id}.json", built["truth"])
        lock = _effective_lock(self.root)
        manifest = {
            "manifest_version": "0.1.0", "run_id": run_id, "dataset_id": built["dataset_id"],
            "engine_version": __version__, "git_commit": _git_commit(PROJECT_ROOT),
            "execution_mode": "SYNTHETIC", "scenario_id": scenario_id,
            "scenario_version": cfg.scenario.scenario_version, "seed": cfg.execution.seed,
            "random_stream_version": STREAM_VERSION,
            "canonicalization_version": hashing.CANON_VERSION,
            "config_hash": built["config_hash"], "dataset_hash": built["dataset_hash"],
            "table_hashes": built["table_hashes"], "ground_truth_hash": built["ground_truth_hash"],
            "dependency_lock_hash": hashing.sha256(lock.read_bytes()) if lock.is_file() else None,
            "row_counts": {n: len(built["tables"][n]) for n in TABLES},
            "storage_backend": "PARQUET_DUCKDB" if store.available() else "UNAVAILABLE",
            "runtime": _runtime(lock),
            "started_at": started, "completed_at": None,
            "validation": {"G1": "NOT_EXECUTED", "G2": "NOT_EXECUTED", "G3": "NOT_APPLICABLE",
                           "G4": "NOT_APPLICABLE", "G5": "NOT_APPLICABLE", "G6": "NOT_APPLICABLE"},
            "evidence_binding_version": EVIDENCE_BINDING_VERSION,
            "verification": {"attempt_id": None, "status": "NOT_EXECUTED", "started_at": None,
                             "completed_at": None, "report_fingerprints": {},
                             "report_paths": {}, "failure": None},
            "publication_status": "NOT_PUBLISHED", "publication_outcome": "NOT_REQUESTED",
            "publication_failure": None,
        }
        write_json(self.manifest_path(run_id), manifest)
        try:
            self.verify(run_id)                                                       # P07-P09
        except VerificationError as exc:
            if publish:
                manifest = self._read_manifest(run_id)
                manifest["publication_status"] = "REJECTED"
                manifest["publication_outcome"] = "REJECTED"
                manifest["publication_failure"] = {
                    "reason_code": exc.code, "stage": exc.stage, "reason": exc.reason,
                    "recorded_at": now(),
                }
                write_json(self.manifest_path(run_id), manifest)
            return run_id
        if publish:                                                                   # P10
            try:
                self.publish(run_id)
            except publication.PostCommitBookkeepingError:
                raise
            except publication.PublicationError:
                pass  # the rejection outcome is recorded without changing the pointer
        return run_id

    def verify(self, run_id: str) -> dict:
        manifest = self._read_manifest(run_id)
        attempt_id = str(uuid.uuid4())
        validation = manifest.get("validation")
        if not isinstance(validation, dict):
            validation = {}
            manifest["validation"] = validation
        validation.update(G1="NOT_EXECUTED", G2="NOT_EXECUTED")
        manifest["completed_at"] = None
        manifest["evidence_binding_version"] = EVIDENCE_BINDING_VERSION
        manifest["verification"] = {
            "attempt_id": attempt_id, "status": "IN_PROGRESS", "started_at": now(),
            "completed_at": None, "report_fingerprints": {}, "report_paths": {}, "failure": None,
        }
        results_dir = self.root / "experiments" / "results" / run_id
        try:
            # Revoke the existing publication proof before the first manifest
            # write. Eligibility already requires BOTH current report aliases;
            # removing one is sufficient across processes. Immutable attempt
            # reports remain available to historical published pointers.
            for gate in ("G1", "G2"):
                (results_dir / f"{gate}.json").unlink(missing_ok=True)
            write_json(self.manifest_path(run_id), manifest)
        except Exception as exc:
            manifest["verification"].update(
                status="FAILED",
                failure={"reason_code": "EVIDENCE", "stage": "INVALIDATION",
                         "reason": str(exc), "recorded_at": now()})
            try:
                write_json(self.manifest_path(run_id), manifest)
            except Exception as diagnostic:
                raise EvidenceWriteError(
                    "EVIDENCE", "INVALIDATION",
                    f"verification invalidation failed ({exc}); diagnostic could not be written "
                    f"({diagnostic}); fresh verify required before retry") from diagnostic
            raise EvidenceWriteError(
                "EVIDENCE", "INVALIDATION", f"could not persist verification invalidation: {exc}") from exc

        try:
            _validate_manifest_shape(manifest, run_id, completed=False)
            _, cfg, staging = self.load(run_id)
            # Candidate asset differences are reported by the gates (G1-20, G2-05).
            cfg = _validate_candidate_identity(
                self.root, manifest, self.config_dir, staging, assets=False)
            # Record the actual verifying interpreter independently of the
            # immutable generation runtime, and bind it to the attempt reports.
            verification_runtime = _runtime(_effective_lock(self.root))
            manifest["verification"]["runtime"] = verification_runtime
            reports = {
                "G1": foundation.g1(staging, manifest, cfg),
                "G2": foundation.g2(staging, manifest, cfg),
            }
            report_bytes = {}
            report_paths = {}
            statuses = {}
            manifest["completed_at"] = now()
            binding = _identity_binding(manifest)
            attempt_dir = self.root / "experiments" / "results" / run_id / "verification_attempts" / attempt_id
            for gate, checks in reports.items():
                statuses[gate] = foundation.gate_status(
                    checks, gate, composite=bool(cfg.scenario.interventions))
                report = {
                    "report_format_version": REPORT_FORMAT_VERSION,
                    "run_id": run_id, "gate": gate, "status": statuses[gate],
                    "verification_attempt_id": attempt_id, "binding": binding,
                    "verification_runtime": verification_runtime,
                    "executed_at": now(), "checks": checks,
                }
                immutable_report_path = attempt_dir / f"{gate}.json"
                write_json(immutable_report_path, report)
                report_path = self.root / "experiments" / "results" / run_id / f"{gate}.json"
                write_json(report_path, report)
                report_bytes[gate] = immutable_report_path.read_bytes()
                report_paths[gate] = f"verification_attempts/{attempt_id}/{gate}.json"

            manifest["validation"].update(statuses)
            manifest["verification"] = {
                "attempt_id": attempt_id, "status": "COMPLETE", "started_at":
                    manifest["verification"]["started_at"], "completed_at": now(),
                "report_fingerprints": {
                    gate: hashlib.sha256(report_bytes[gate]).hexdigest() for gate in ("G1", "G2")
                },
                "report_paths": report_paths, "runtime": verification_runtime,
                "failure": None,
            }
            write_json(self.manifest_path(run_id), manifest)
            return reports
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception as exc:
            code = getattr(exc, "code", "EVIDENCE")
            stage = getattr(exc, "stage", "VERIFICATION")
            reason = getattr(exc, "reason", str(exc)) or type(exc).__name__
            manifest["validation"].update(G1="NOT_EXECUTED", G2="NOT_EXECUTED")
            manifest["completed_at"] = None
            manifest["verification"] = {
                "attempt_id": attempt_id, "status": "FAILED",
                "started_at": manifest["verification"]["started_at"], "completed_at": None,
                "report_fingerprints": {}, "report_paths": {},
                "runtime": manifest["verification"].get("runtime"), "failure": {
                    "reason_code": code, "stage": stage, "reason": reason, "recorded_at": now(),
                },
            }
            try:
                write_json(self.manifest_path(run_id), manifest)
            except Exception as write_exc:
                raise EvidenceWriteError(
                    "EVIDENCE", "DIAGNOSTIC_WRITE",
                    f"verification failed ({reason}); could not persist diagnostic: {write_exc}") from write_exc
            if isinstance(exc, EvidenceError):
                raise VerificationError(exc.code, exc.stage, exc.reason) from exc
            raise VerificationError(code, stage, reason) from exc

    def publish(self, run_id: str):
        manifest = self._read_manifest(run_id)
        staging = self.root / "data" / "staging" / run_id
        was_published = (manifest.get("publication_status") == "PUBLISHED"
                         or self._pointer_names(run_id))
        try:
            # Reconcile a release whose pointer committed but whose manifest update failed.
            recovered = (None if manifest.get("publication_status") == "PUBLISHED"
                         else self._recover_committed_pointer(run_id))
            if recovered is not None:
                self._record_committed(manifest, recovered)
                return recovered
            pointer = publication.publish(
                self.root, manifest, staging,
                evidence_validator=lambda: validate_persisted_evidence(
                    self.root, run_id, self.config_dir))
        except publication.PostCommitBookkeepingError:
            raise
        except publication.PublicationError as exc:
            if not was_published:
                manifest["publication_status"] = "REJECTED"
                manifest["publication_outcome"] = "REJECTED"
                manifest["publication_failure"] = {
                    "reason_code": exc.code, "stage": exc.stage, "reason": exc.reason,
                    "recorded_at": now(),
                }
                try:
                    write_json(self.manifest_path(run_id), manifest)
                except Exception as write_exc:
                    raise publication.PublicationError(
                        f"{exc.reason}; rejection diagnostic could not be written: {write_exc}",
                        code="PRECOMMIT_IO", stage="DIAGNOSTIC_WRITE", run_id=run_id,
                    ) from write_exc
            raise
        self._record_committed(manifest, pointer)
        return pointer

    def _record_committed(self, manifest: dict, pointer: dict) -> None:
        """Both initial bookkeeping and reconciliation are postcommit."""
        run_id = pointer["run_id"]
        manifest["publication_status"] = "PUBLISHED"
        manifest["publication_outcome"] = "COMMITTED"
        manifest["publication_failure"] = None
        manifest["release_id"] = pointer["release_id"]
        try:
            write_json(self.manifest_path(run_id), manifest)
        except Exception as exc:
            raise publication.PostCommitBookkeepingError(
                f"release {pointer['release_id']} committed; manifest bookkeeping failed: {exc}",
                run_id=run_id, release_id=pointer["release_id"],
            ) from exc

    def _pointer_names(self, run_id: str) -> bool:
        path = self.root / "data" / "published" / "current_release.json"
        try:
            pointer = strict_json_loads(path.read_bytes(), str(path))
        except (OSError, ValueError):
            return False
        return isinstance(pointer, dict) and pointer.get("run_id") == run_id

    def _recover_committed_pointer(self, run_id: str) -> dict | None:
        pointer_path = self.root / "data" / "published" / "current_release.json"
        if not pointer_path.is_file():
            return None
        try:
            pointer = strict_json_loads(pointer_path.read_bytes(), str(pointer_path))
        except (OSError, ValueError):
            return None
        if (not isinstance(pointer, dict) or pointer.get("run_id") != run_id
                or "verification_attempt_id" not in pointer):
            return None
        # This is reconciliation of an existing commit, not a new publication.
        # A subsequent failed verify may have revoked the current aliases;
        # immutable historical proof remains authoritative for the committed pointer.
        return validate_release_pointer(self.root, pointer)
