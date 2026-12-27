"""VIS context v0.1.0: read-only adapter over C15 and persisted run evidence.

No Streamlit and no analytical logic here. Nothing in this module writes, and
nothing reads experiments/ground_truth.
"""
import hashlib
import itertools
import re
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from cie import config, consumption
from cie.contracts import SCHEMA_VERSION, TABLES
from cie.orchestration.pipeline import (
    EVIDENCE_BINDING_VERSION,
    REPORT_FORMAT_VERSION,
    _identity_binding,
    strict_json_loads,
    validate_release_pointer,
)
from cie.storage import hashing
from cie.validation import foundation

CONTEXT_VERSION = "0.1.0"
PREVIEW_LIMIT = 500

AVAILABLE = "AVAILABLE"
UNAVAILABLE = "UNAVAILABLE"
NOT_APPLICABLE = "NOT_APPLICABLE"
NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
NOT_VALIDATED = "NOT_VALIDATED"
ERROR = "ERROR"

PUBLISHED = "PUBLISHED"
RUN_INSPECTION = "RUN_INSPECTION"
EXPERIMENT_COMPARISON = "EXPERIMENT_COMPARISON"

GATES = ("G1", "G2")
FUTURE_GATES = ("G3", "G4", "G5", "G6")

_RUN_ID = re.compile(r"RUN-[0-9a-fA-F-]{36}")
_DATASET_ID = re.compile(r"DS-[0-9a-f]{64}")
_ATTEMPT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_RELEASE_ID = re.compile(r"REL-[0-9a-fA-F-]{36}")
_BINDING_FIELDS = {"verification_attempt_id", "report_paths", "report_fingerprints"}
_RUN_STATES = {"COMPLETE", "FAILED", "IN_PROGRESS", "NOT_EXECUTED"}
_GATE_STATES = {"PASS", "FAIL", "SKIP", "NOT_EXECUTED", "NOT_APPLICABLE"}


class ReadError(Exception):
    """A controlled read, parse, identity or evidence failure."""


def safe_run_id(value) -> bool:
    return isinstance(value, str) and bool(_RUN_ID.fullmatch(value))


def _inside(root: Path, *parts: str) -> Path:
    """A path under root; symlinks or separators that escape it are rejected."""
    path = Path(root).joinpath(*parts)
    if not path.resolve().is_relative_to(Path(root).resolve()):
        raise ReadError("path escapes the project root")
    return path


def _read_object(path: Path) -> tuple[dict, bytes]:
    try:
        raw = path.read_bytes()
        value = strict_json_loads(raw, path.name)
    except FileNotFoundError:
        raise ReadError(f"{path.name} is missing") from None
    except (OSError, ValueError, RecursionError) as exc:
        raise ReadError(f"{path.name} is unreadable or malformed: {type(exc).__name__}") from None
    if not isinstance(value, dict):
        raise ReadError(f"{path.name} is not a JSON object")
    return value, raw


def validate_manifest_for_ui(manifest: dict, expected_run_id: str | None = None) -> dict:
    """Validate the persisted shapes consumed by Explorer, Lab and evidence views."""
    if not isinstance(manifest, dict):
        raise ReadError("manifest is not an object")
    run_id = manifest.get("run_id")
    if not safe_run_id(run_id) or (expected_run_id is not None and run_id != expected_run_id):
        raise ReadError("manifest run_id is unsafe or inconsistent")

    for key in ("scenario_id", "scenario_version", "engine_version", "started_at",
                "publication_status"):
        if not isinstance(manifest.get(key), str) or not manifest[key]:
            raise ReadError(f"manifest {key} is missing or malformed")
    seed = manifest.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ReadError("manifest seed is missing or malformed")
    if (not isinstance(manifest.get("dataset_hash"), str)
            or not _SHA256.fullmatch(manifest["dataset_hash"])
            or manifest.get("dataset_id") != f"DS-{manifest['dataset_hash']}"):
        raise ReadError("manifest dataset identity is malformed")
    if not isinstance(manifest.get("config_hash"), str) or not _SHA256.fullmatch(
            manifest["config_hash"]):
        raise ReadError("manifest config_hash is missing or malformed")
    try:
        datetime.fromisoformat(manifest["started_at"])
    except ValueError:
        raise ReadError("manifest started_at is malformed") from None

    counts = manifest.get("row_counts")
    if not isinstance(counts, dict) or set(counts) != set(TABLES):
        raise ReadError("manifest row_counts must contain the complete table registry")
    for name, count in counts.items():
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ReadError(f"manifest row_counts.{name} is missing or malformed")

    binding_version = manifest.get("evidence_binding_version")
    if (binding_version is not None and binding_version != EVIDENCE_BINDING_VERSION):
        raise ReadError("manifest evidence binding version is unsupported")

    validation = manifest.get("validation")
    if not isinstance(validation, dict):
        raise ReadError("manifest validation is malformed")
    for gate in GATES:
        status = validation.get(gate)
        if not isinstance(status, str) or status not in _GATE_STATES:
            raise ReadError(f"manifest validation.{gate} is missing or malformed")

    verification = manifest.get("verification")
    if verification is None and binding_version is not None:
        raise ReadError("bound manifest is missing its verification record")
    if verification is not None:
        if not isinstance(verification, dict):
            raise ReadError("manifest verification is malformed")
        state = verification.get("status")
        if not isinstance(state, str) or state not in _RUN_STATES:
            raise ReadError("manifest verification.status is missing or malformed")
        if state == "COMPLETE":
            if binding_version != EVIDENCE_BINDING_VERSION:
                raise ReadError("complete verification has no supported evidence binding version")
            attempt = verification.get("attempt_id")
            paths = verification.get("report_paths")
            fingerprints = verification.get("report_fingerprints")
            runtime = verification.get("runtime")
            if not isinstance(attempt, str) or not _ATTEMPT_ID.fullmatch(attempt):
                raise ReadError("manifest verification attempt is malformed")
            expected_paths = {gate: f"verification_attempts/{attempt}/{gate}.json"
                              for gate in GATES}
            if paths != expected_paths:
                raise ReadError("manifest verification report paths are malformed")
            if (not isinstance(fingerprints, dict) or set(fingerprints) != set(GATES)
                    or any(not isinstance(value, str) or not _SHA256.fullmatch(value)
                           for value in fingerprints.values())):
                raise ReadError("manifest verification report fingerprints are malformed")
            if not isinstance(runtime, dict):
                raise ReadError("manifest verification runtime is malformed")
        elif verification.get("failure") is not None and not isinstance(
                verification.get("failure"), dict):
            raise ReadError("manifest verification failure is malformed")
    return manifest


def make_context(source_mode: str, view: str, **values) -> dict:
    """Every context carries every field; unsupported ones stay NOT_APPLICABLE."""
    context = {"context_version": CONTEXT_VERSION, "source_mode": source_mode, "view": view}
    for key in ("dataset_id", "run_id", "release_id", "scenario_id", "seed",
                "verification_attempt_id", "validation_status", "validation_profile",
                "engine_version", "schema_version", "published_at", "evidence_cutoff"):
        context[key] = values.get(key)
    context["scope"] = values.get("scope", "Whole dataset")
    for key in ("baseline_period", "current_period", "product_scope", "customer_scope",
                "geography_scope", "channel_scope", "metric_version"):
        context[key] = NOT_APPLICABLE
    return context


# --- runs ---------------------------------------------------------------------

def load_runs(root: Path) -> tuple[list[dict], list[str]]:
    """Readable manifests, newest first, plus an explicit list of unreadable ones."""
    runs, errors = [], []
    for path in sorted((Path(root) / "experiments" / "manifests").glob("RUN-*.json")):
        try:
            if not safe_run_id(path.stem):
                raise ReadError(f"{path.name}: unsafe run id")
            manifest, _ = _read_object(_inside(root, "experiments", "manifests", path.name))
            validate_manifest_for_ui(manifest, path.stem)
            runs.append(manifest)
        except ReadError as exc:
            errors.append(str(exc))
    runs.sort(key=lambda m: str(m.get("started_at")), reverse=True)
    return runs, errors


def run_config(root: Path, manifest: dict) -> dict:
    """The run's persisted resolved configuration, checked against its manifest hash."""
    run_id = manifest.get("run_id")
    if not safe_run_id(run_id):
        raise ReadError("unsafe run id")
    raw, _ = _read_object(_inside(root, "experiments", "results", run_id, "resolved_config.json"))
    try:
        resolved = config.build(raw).model_dump(mode="json")
    except Exception as exc:
        raise ReadError(f"resolved configuration is invalid: {type(exc).__name__}") from None
    if hashing.sha256(hashing.canonical_json(resolved)) != manifest.get("config_hash"):
        raise ReadError("resolved configuration does not match the manifest hash")
    return resolved


def run_context(manifest: dict, pointer_run_id: str | None, view: str,
                mode: str = RUN_INSPECTION) -> dict:
    verification = manifest.get("verification") or {}
    validation = manifest.get("validation") or {}
    stored = ", ".join(f"{g} {validation.get(g, 'NOT_EXECUTED')}" for g in GATES)
    if verification.get("status") != "COMPLETE":
        stored = f"{NOT_VALIDATED} (stored {stored})"
    context = make_context(
        mode, view,
        dataset_id=manifest.get("dataset_id"), run_id=manifest.get("run_id"),
        scenario_id=manifest.get("scenario_id"), seed=manifest.get("seed"),
        verification_attempt_id=verification.get("attempt_id"),
        validation_status=stored,
        validation_profile="FOUNDATION",
        engine_version=manifest.get("engine_version"),
        evidence_cutoff=verification.get("completed_at") or manifest.get("completed_at"),
    )
    context["verification_state"] = verification.get("status", "LEGACY_UNBOUND")
    context["publication_status"] = manifest.get("publication_status")
    context["is_current_release"] = (pointer_run_id is not None
                                     and manifest.get("run_id") == pointer_run_id)
    return context


# --- evidence -----------------------------------------------------------------

@dataclass
class GateEvidence:
    gate: str
    availability: str
    status: str = "NOT_EXECUTED"      # stored validation state, never inferred
    detail: str = ""
    checks: list = field(default_factory=list)
    attempt_id: str | None = None
    fingerprint: str | None = None
    path: str | None = None


def _report(root: Path, run_id: str, gate: str, relative: str, composite: bool,
            *, expected_attempt: str | None = None,
            expected_binding: dict | None = None,
            expected_runtime: dict | None = None):
    report, raw = _read_object(_inside(root, "experiments", "results", run_id, relative))
    report_version = report.get("report_format_version")
    if (report_version != REPORT_FORMAT_VERSION
            and not (expected_attempt is None and report_version is None)):
        raise ReadError(f"{gate} report format is unsupported")
    if expected_attempt is not None:
        if report.get("verification_attempt_id") != expected_attempt:
            raise ReadError(f"{gate} report attempt does not match the latest verification")
        if report.get("binding") != expected_binding:
            raise ReadError(f"{gate} report binding does not match the complete manifest identity")
        if report.get("verification_runtime") != expected_runtime:
            raise ReadError(f"{gate} report runtime does not match the latest verification")
    try:
        aggregate = foundation.validate_gate_checks(report.get("checks"), gate, composite=composite)
    except foundation.GateRegistryError as exc:
        raise ReadError(f"{gate} registry rejected: {exc}") from None
    if report.get("gate") != gate or report.get("run_id") != run_id:
        raise ReadError(f"{gate} report belongs to another run or gate")
    if report.get("status") != aggregate:
        raise ReadError(f"{gate} report status disagrees with its checks")
    return report, raw, aggregate


def _rows(report: dict) -> list[dict]:
    entries = sorted(report["checks"].items())
    keys = ["violations", "detail"]
    # Evidence metadata is part of the G2 contract only.
    keys += [k for k in ("verification_scope", "evidence_type", "fixture_version")
             if any(k in entry for _, entry in entries)]

    def text(entry, key):
        if entry.get(key) is not None:
            return str(entry[key])
        return "" if key == "detail" else NOT_APPLICABLE

    return [{"check": check, "status": entry.get("status"), **{k: text(entry, k) for k in keys}}
            for check, entry in entries]


def latest_evidence(root: Path, manifest: dict) -> tuple[dict, list[GateEvidence]]:
    """The selected run's latest verification attempt (not the published proof).

    Checks report fingerprints and lineage; does not re-check storage.
    """
    run_id = manifest.get("run_id")
    verification = manifest.get("verification")
    summary = {"state": "LEGACY_UNBOUND", "failure": None, "attempt_id": None}
    if verification:
        summary = {"state": verification.get("status", "NOT_EXECUTED"),
                   "failure": verification.get("failure"),
                   "attempt_id": verification.get("attempt_id")}
    if not safe_run_id(run_id):
        return summary, [GateEvidence(g, ERROR, detail="unsafe run id") for g in GATES]
    try:
        validate_manifest_for_ui(manifest, run_id)
    except ReadError as exc:
        summary["state"] = ERROR
        summary["failure"] = {"reason": str(exc)}
        validation = manifest.get("validation") if isinstance(manifest.get("validation"), dict) else {}
        return summary, [GateEvidence(
            g, ERROR, status=validation.get(g, "NOT_EXECUTED"), detail=str(exc)) for g in GATES]
    if verification and summary["state"] != "COMPLETE":
        # Aliases may belong to another attempt, so none are shown.
        return summary, [GateEvidence(g, NOT_VALIDATED, detail="latest verification did not complete",
                                      attempt_id=summary["attempt_id"]) for g in GATES]
    try:
        cfg = run_config(root, manifest)
    except ReadError as exc:
        return summary, [GateEvidence(g, ERROR, detail=str(exc)) for g in GATES]
    composite = bool(cfg["scenario"]["interventions"])
    out = []
    for gate in GATES:
        try:
            if not verification:
                relative = f"{gate}.json"
                if not _inside(root, "experiments", "results", run_id, relative).is_file():
                    out.append(GateEvidence(gate, UNAVAILABLE, detail="no persisted report"))
                    continue
                report, _, status = _report(root, run_id, gate, relative, composite)
                out.append(GateEvidence(
                    gate, NOT_VALIDATED, status, "legacy report, not bound to an attempt",
                    _rows(report), path=relative))
                continue
            attempt = summary["attempt_id"]
            if not isinstance(attempt, str) or not _ATTEMPT_ID.fullmatch(attempt):
                raise ReadError("verification attempt id is malformed")
            relative = f"verification_attempts/{attempt}/{gate}.json"
            if (verification.get("report_paths") or {}).get(gate) != relative:
                raise ReadError(f"{gate} report path is inconsistent")
            report, raw, status = _report(
                root, run_id, gate, relative, composite,
                expected_attempt=attempt,
                expected_binding=_identity_binding(manifest),
                expected_runtime=verification["runtime"])
            digest = hashlib.sha256(raw).hexdigest()
            if digest != (verification.get("report_fingerprints") or {}).get(gate):
                raise ReadError(f"{gate} report fingerprint mismatch")
            if (report.get("verification_attempt_id") != attempt
                    or (manifest.get("validation") or {}).get(gate) != status):
                raise ReadError(f"{gate} report does not match the manifest")
            alias = _inside(root, "experiments", "results", run_id, f"{gate}.json")
            try:
                if alias.read_bytes() != raw:
                    raise ReadError(f"{gate} current report alias differs from its bound attempt")
            except OSError:
                raise ReadError(f"{gate} current report alias is missing or unreadable") from None
            out.append(GateEvidence(gate, AVAILABLE, status, "bound to the latest attempt",
                                    _rows(report), attempt, digest, relative))
        except (ReadError, AttributeError, KeyError, TypeError) as exc:
            out.append(GateEvidence(
                gate, ERROR, status=(manifest.get("validation") or {}).get(gate, "NOT_EXECUTED"),
                detail=str(exc)))
    return summary, out


# --- published release --------------------------------------------------------

@dataclass
class Published:
    availability: str
    message: str
    context: dict
    pointer: dict | None = None
    manifest: dict | None = None
    rows: list | None = None
    evidence: list = field(default_factory=list)


def _pointer_path(root: Path) -> Path:
    return Path(root) / "data" / "published" / "current_release.json"


def _pointer_bytes(root: Path) -> bytes | None:
    try:
        return _pointer_path(root).read_bytes()
    except FileNotFoundError:
        return None


def pointer_run_id(root: Path) -> str | None:
    """Only for the historical 'is current' marker; says nothing about validity."""
    try:
        pointer, _ = _read_object(_pointer_path(root))
    except ReadError:
        return None
    run_id = pointer.get("run_id")
    if not safe_run_id(run_id):
        return None
    try:
        manifest, _ = _read_object(_inside(root, "experiments", "manifests", f"{run_id}.json"))
        validate_manifest_for_ui(manifest, run_id)
        _validate_pointer_envelope(pointer, manifest)
    except ReadError:
        return None
    return run_id


def _validate_pointer_envelope(pointer: dict, manifest: dict) -> bool:
    """Validate common pointer fields and classify genuine legacy vs partial binding.

    Returns True for a complete bound pointer, False only for a genuine legacy pointer.
    """
    if not isinstance(pointer, dict):
        raise ReadError("release pointer is not an object")
    for key in ("release_id", "run_id", "dataset_id", "dataset_hash", "engine_version",
                "published_at", "validation_profile", "validation_status"):
        if key not in pointer:
            raise ReadError(f"release pointer {key} is missing")
    if (not isinstance(pointer["release_id"], str)
            or not _RELEASE_ID.fullmatch(pointer["release_id"])):
        raise ReadError("release pointer release_id is malformed")
    try:
        UUID(pointer["release_id"][4:])
    except ValueError:
        raise ReadError("release pointer release_id is malformed") from None
    if (not safe_run_id(pointer["run_id"])
            or pointer["run_id"] != manifest.get("run_id")
            or pointer["dataset_id"] != manifest.get("dataset_id")
            or pointer["dataset_hash"] != manifest.get("dataset_hash")
            or pointer["dataset_id"] != f"DS-{pointer['dataset_hash']}"):
        raise ReadError("release pointer and manifest identity disagree")
    if (pointer["engine_version"] != manifest.get("engine_version")
            or not isinstance(pointer["engine_version"], str)):
        raise ReadError("release pointer engine version disagrees with the manifest")
    if pointer["validation_profile"] != "FOUNDATION" or pointer["validation_status"] != "PASS":
        raise ReadError("release pointer validation identity is unsupported")
    if not isinstance(pointer["published_at"], str):
        raise ReadError("release pointer published_at is malformed")
    try:
        datetime.fromisoformat(pointer["published_at"])
    except ValueError:
        raise ReadError("release pointer published_at is malformed") from None

    present = _BINDING_FIELDS.intersection(pointer)
    manifest_verification = manifest.get("verification") or {}
    manifest_indicates_binding = bool(
        manifest.get("evidence_binding_version")
        or manifest_verification.get("attempt_id")
        or manifest_verification.get("report_paths")
        or manifest_verification.get("report_fingerprints"))
    if not present:
        if manifest_indicates_binding:
            raise ReadError("bound manifest has a legacy-shaped pointer; lineage fields are missing")
        return False
    if present != _BINDING_FIELDS:
        raise ReadError("release pointer has partial evidence-binding fields")
    attempt = pointer["verification_attempt_id"]
    paths = pointer["report_paths"]
    fingerprints = pointer["report_fingerprints"]
    if not isinstance(attempt, str) or not _ATTEMPT_ID.fullmatch(attempt):
        raise ReadError("release pointer verification attempt is malformed")
    expected_paths = {gate: f"verification_attempts/{attempt}/{gate}.json" for gate in GATES}
    if paths != expected_paths:
        raise ReadError("release pointer report paths are malformed")
    if (not isinstance(fingerprints, dict) or set(fingerprints) != set(GATES)
            or any(not isinstance(value, str) or not _SHA256.fullmatch(value)
                   for value in fingerprints.values())):
        raise ReadError("release pointer report fingerprints are malformed")
    if not manifest_indicates_binding:
        raise ReadError("release pointer is bound but its manifest has no binding contract")
    return True


def published(root: Path, view: str, table: str | None = None) -> Published:
    """One coherent snapshot: resolve the pointer once, validate, read, re-compare."""
    context = make_context(PUBLISHED, view)

    def failed(availability, message):
        return Published(availability, message, make_context(PUBLISHED, view))

    if table is not None and table not in TABLES:
        return failed(ERROR, "unknown table")
    try:
        before = _pointer_bytes(root)
        if before is None:
            return failed(UNAVAILABLE, "No published release.")
        pointer, _ = _read_object(_pointer_path(root))
        run_id, dataset_id = pointer.get("run_id"), pointer.get("dataset_id")
        if (not safe_run_id(run_id) or not isinstance(dataset_id, str)
                or not _DATASET_ID.fullmatch(dataset_id)):
            raise ReadError("release pointer identity is malformed")
        _inside(root, "data", "canonical", dataset_id, "foundation.duckdb")
        manifest, _ = _read_object(_inside(root, "experiments", "manifests", f"{run_id}.json"))
        validate_manifest_for_ui(manifest, run_id)

        bound = _validate_pointer_envelope(pointer, manifest)
        if bound:
            validate_release_pointer(Path(root), pointer)

        evidence = []
        if bound:
            cfg = run_config(root, manifest)
            for gate in GATES:
                relative = pointer["report_paths"][gate]
                report, raw, status = _report(
                    root, run_id, gate, relative, bool(cfg["scenario"]["interventions"]))
                digest = hashlib.sha256(raw).hexdigest()
                if digest != pointer["report_fingerprints"][gate]:
                    raise ReadError(f"published {gate} fingerprint mismatch")
                evidence.append(GateEvidence(
                    gate, AVAILABLE, status, "immutable proof bound to this release",
                    _rows(report), pointer["verification_attempt_id"], digest, relative))
        rows = None if table is None else consumption.read_published(Path(root), table, PREVIEW_LIMIT)

        if _pointer_bytes(root) != before:
            return failed(UNAVAILABLE, "The release changed while it was being read. Reload to continue.")
    except Exception as exc:  # fail closed: any read failure is an ERROR, never empty data
        reason = getattr(exc, "reason", None) or (str(exc) if isinstance(exc, ReadError)
                                                  else type(exc).__name__)
        return failed(ERROR, f"Published release could not be read or verified: {reason}")

    context.update(
        dataset_id=dataset_id, run_id=run_id, release_id=pointer.get("release_id"),
        scenario_id=manifest.get("scenario_id"), seed=manifest.get("seed"),
        verification_attempt_id=pointer.get("verification_attempt_id"),
        validation_status=NOT_VALIDATED if not bound else pointer.get("validation_status"),
        validation_profile=pointer.get("validation_profile"),
        engine_version=pointer.get("engine_version"), schema_version=SCHEMA_VERSION,
        published_at=pointer.get("published_at"), evidence_cutoff=pointer.get("published_at"),
    )
    if not bound:
        return Published(
            NOT_VALIDATED,
            "LEGACY_UNBOUND: this release predates evidence binding; its lineage is not verified.",
            context, pointer, manifest, rows)
    return Published(AVAILABLE, "Release lineage and stored G1/G2 proof verified read-only.",
                     context, pointer, manifest, rows, evidence)


# --- candidate preview (assurance only) ---------------------------------------

def candidate_rows(root: Path, run_id: str, table: str) -> list[dict]:
    if not safe_run_id(run_id) or table not in TABLES:
        raise ReadError("unsafe run id or unknown table")
    path = _inside(root, "data", "staging", run_id, f"{table}.canon.jsonl")
    try:
        with path.open("rb") as stream:
            payload = b"".join(itertools.islice(stream, PREVIEW_LIMIT))
        return hashing.parse_payload(table, payload)
    except FileNotFoundError:
        raise ReadError(f"{path.name} is missing") from None
    except (OSError, ValueError, TypeError, ArithmeticError, RecursionError) as exc:
        raise ReadError(f"{path.name} is unreadable or malformed: {type(exc).__name__}") from None
