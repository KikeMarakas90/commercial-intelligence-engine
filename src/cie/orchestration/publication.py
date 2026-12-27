"""Fail-closed publication and atomic current-release pointer updates."""
import datetime as dt
import json
import os
import shutil
import uuid
from pathlib import Path

from ..validation import foundation


class PublicationError(RuntimeError):
    def __init__(
        self, reason: str, *, code: str = "ELIGIBILITY", stage: str = "ELIGIBILITY",
        run_id: str | None = None,
    ):
        super().__init__(reason)
        self.reason = reason
        self.code = code
        self.stage = stage
        self.run_id = run_id


class PostCommitBookkeepingError(PublicationError):
    def __init__(self, reason: str, *, run_id: str, release_id: str):
        super().__init__(reason, code="POSTCOMMIT_BOOKKEEPING", stage="BOOKKEEPING", run_id=run_id)
        self.release_id = release_id
        self.committed = True


def reasons_against(manifest: dict, staging: Path) -> list[str]:
    reasons = []
    validation = manifest.get("validation")
    if not isinstance(validation, dict):
        return ["manifest validation summary is missing"]
    for gate in ("G1", "G2"):
        if validation.get(gate) != "PASS":
            reasons.append(f"{gate} is {validation.get(gate, 'MISSING')}")
    required = (
        "run_id", "dataset_id", "dataset_hash", "config_hash", "ground_truth_hash",
        "dependency_lock_hash", "table_hashes", "row_counts", "completed_at",
    )
    reasons += [f"manifest field missing: {key}" for key in required if not manifest.get(key)]
    if manifest.get("storage_backend") != "PARQUET_DUCKDB":
        reasons.append("storage backend is not verified")
    reasons += [f"candidate asset mismatch: {name}"
                for name in foundation.candidate_intact(staging, manifest)]
    return reasons


def _write_pointer_temp(path: Path, pointer: dict) -> Path:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    payload = json.dumps(pointer, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        return temp
    except Exception:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass  # preserve the original precommit failure
        raise


def _validate_directory(directory: Path, manifest: dict, stage: str) -> None:
    errors = foundation._storage_errors(directory, manifest)
    if errors:
        raise PublicationError(
            f"{stage} storage verification failed: " + "; ".join(errors),
            code="STORAGE", stage=stage, run_id=manifest.get("run_id"),
        )


def publish(
    root: Path, manifest: dict, staging: Path, *, evidence_validator,
) -> dict:
    """Publish only after fresh report, candidate, and storage validation.

    This operation assumes one writer and no out-of-band mutation of candidate
    or canonical assets. The pointer replacement is the commit linearization point.
    """
    root = Path(root)
    staging = Path(staging)
    run_id = manifest.get("run_id")
    try:
        preliminary = reasons_against(manifest, staging)
    except Exception as exc:
        raise PublicationError(
            f"eligibility check failed: {type(exc).__name__}: {exc}",
            code="EVIDENCE", stage="ELIGIBILITY", run_id=run_id,
        ) from exc
    if preliminary:
        raise PublicationError(
            "; ".join(preliminary), code="ELIGIBILITY", stage="ELIGIBILITY", run_id=run_id,
        )
    try:
        bound_manifest, _, bound_staging = evidence_validator()
    except Exception as exc:
        code = getattr(exc, "code", "EVIDENCE")
        stage = getattr(exc, "stage", "EVIDENCE")
        reason = getattr(exc, "reason", str(exc))
        raise PublicationError(
            f"publication eligibility rejected: {reason}", code=code, stage=stage, run_id=run_id,
        ) from exc
    if bound_manifest.get("run_id") != run_id or bound_staging != staging:
        raise PublicationError(
            "evidence validator returned a different run or candidate",
            code="EVIDENCE", stage="BINDING", run_id=run_id,
        )
    manifest = bound_manifest
    reasons = reasons_against(manifest, staging)
    if reasons:
        raise PublicationError("; ".join(reasons), code="ELIGIBILITY", stage="ELIGIBILITY", run_id=run_id)

    # Re-read the candidate at the publication boundary, even when a dataset
    # target already exists and may be reused.
    _validate_directory(staging, manifest, "CANDIDATE")
    target = root / "data" / "canonical" / manifest["dataset_id"]
    published_dir = root / "data" / "published"
    temp_target = None
    try:
        published_dir.mkdir(parents=True, exist_ok=True)
        if target.exists():
            _validate_directory(target, manifest, "EXISTING_TARGET")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            temp_target = target.with_name(f".tmp-{uuid.uuid4().hex}")
            shutil.copytree(staging, temp_target)
            _validate_directory(temp_target, manifest, "TEMP_COPY")
            os.replace(temp_target, target)
            temp_target = None
            try:
                _validate_directory(target, manifest, "PROMOTED_TARGET")
            except Exception:
                # Only the unreferenced target created by this attempt is removed.
                shutil.rmtree(target, ignore_errors=True)
                raise

        pointer = {
            "release_id": f"REL-{uuid.uuid4()}",
            "dataset_id": manifest["dataset_id"],
            "run_id": run_id,
            "engine_version": manifest["engine_version"],
            "dataset_hash": manifest["dataset_hash"],
            "verification_attempt_id": manifest["verification"]["attempt_id"],
            "report_fingerprints": manifest["verification"]["report_fingerprints"],
            "report_paths": manifest["verification"]["report_paths"],
            "published_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "validation_profile": "FOUNDATION",
            "validation_status": "PASS",
        }
        pointer_path = published_dir / "current_release.json"
        temp_pointer = _write_pointer_temp(pointer_path, pointer)
        try:
            os.replace(temp_pointer, pointer_path)
        except OSError:
            try:
                temp_pointer.unlink(missing_ok=True)
            except OSError:
                pass  # the failed replacement is the primary error
            raise
        # The rename consumed the temp file. No fallible cleanup belongs
        # after the commit linearization point.
        return pointer
    except PublicationError:
        raise
    except OSError as exc:
        raise PublicationError(
            f"precommit storage operation failed: {exc}",
            code="PRECOMMIT_IO", stage="PRECOMMIT", run_id=run_id,
        ) from exc
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception as exc:
        raise PublicationError(
            f"unexpected precommit failure: {type(exc).__name__}: {exc}",
            code="PRECOMMIT_IO", stage="PRECOMMIT", run_id=run_id,
        ) from exc
    finally:
        if temp_target is not None:
            shutil.rmtree(temp_target, ignore_errors=True)
