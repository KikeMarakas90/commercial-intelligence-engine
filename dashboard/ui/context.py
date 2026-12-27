"""VIS context v0.1.0: read-only adapter over C15 and persisted run evidence.

No Streamlit and no analytical logic here. Nothing in this module writes, and
nothing reads experiments/ground_truth.
"""
import hashlib
import itertools
import re
from dataclasses import dataclass, field
from pathlib import Path

from cie import config, consumption
from cie.contracts import SCHEMA_VERSION, TABLES
from cie.orchestration.pipeline import strict_json_loads, validate_release_pointer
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
            if manifest.get("run_id") != path.stem:
                raise ReadError(f"{path.name}: run_id does not match the file name")
            for key in ("validation", "verification"):
                if not isinstance(manifest.get(key, {}), dict):
                    raise ReadError(f"{path.name}: {key} is malformed")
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


def _report(root: Path, run_id: str, gate: str, relative: str, composite: bool):
    report, raw = _read_object(_inside(root, "experiments", "results", run_id, relative))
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
            report, raw, status = _report(root, run_id, gate, relative, composite)
            digest = hashlib.sha256(raw).hexdigest()
            if digest != (verification.get("report_fingerprints") or {}).get(gate):
                raise ReadError(f"{gate} report fingerprint mismatch")
            if (report.get("verification_attempt_id") != attempt
                    or (report.get("binding") or {}).get("dataset_id") != manifest.get("dataset_id")
                    or (manifest.get("validation") or {}).get(gate) != status):
                raise ReadError(f"{gate} report does not match the manifest")
            out.append(GateEvidence(gate, AVAILABLE, status, "bound to the latest attempt",
                                    _rows(report), attempt, digest, relative))
        except (ReadError, AttributeError, TypeError) as exc:
            out.append(GateEvidence(gate, ERROR, detail=str(exc)))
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
    return run_id if safe_run_id(run_id) else None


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
        if manifest.get("run_id") != run_id or manifest.get("dataset_id") != dataset_id:
            raise ReadError("release pointer and manifest identity disagree")

        legacy = "verification_attempt_id" not in pointer
        if not legacy:
            validate_release_pointer(Path(root), pointer)

        evidence = []
        if not legacy:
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
        validation_status=NOT_VALIDATED if legacy else pointer.get("validation_status"),
        validation_profile=pointer.get("validation_profile"),
        engine_version=pointer.get("engine_version"), schema_version=SCHEMA_VERSION,
        published_at=pointer.get("published_at"), evidence_cutoff=pointer.get("published_at"),
    )
    if legacy:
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
