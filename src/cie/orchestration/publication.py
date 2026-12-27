"""Eligibility + atomic last-valid-release pointer (spec 13)."""
import datetime as dt
import json
import os
import shutil
import uuid
from pathlib import Path

from ..validation import foundation

REQUIRED = ("run_id", "dataset_id", "dataset_hash", "config_hash", "ground_truth_hash",
            "dependency_lock_hash", "table_hashes", "completed_at")


class PublicationError(RuntimeError):
    pass


def reasons_against(manifest: dict, staging: Path) -> list[str]:
    reasons = [f"{g} is {manifest['validation'][g]}" for g in ("G1", "G2")
               if manifest["validation"][g] != "PASS"]
    reasons += [f"manifest field missing: {k}" for k in REQUIRED if not manifest.get(k)]
    if manifest.get("storage_backend") != "PARQUET_DUCKDB":
        reasons.append("storage not verified")
    if manifest.get("table_hashes") and foundation.candidate_intact(staging, manifest):
        reasons.append("candidate assets modified")
    return reasons


def publish(root: Path, manifest: dict, staging: Path) -> dict:
    reasons = reasons_against(manifest, staging)
    if reasons:
        raise PublicationError("; ".join(reasons))
    target = root / "data" / "canonical" / manifest["dataset_id"]
    published = root / "data" / "published"
    published.mkdir(parents=True, exist_ok=True)
    try:
        if target.exists():   # immutable: reuse only if identical
            if foundation.candidate_intact(target, manifest):
                raise PublicationError("existing snapshot is corrupted")
        else:
            temp = target.with_name(f".tmp-{uuid.uuid4().hex}")
            shutil.copytree(staging, temp)
            os.replace(temp, target)
        pointer = {
            "release_id": f"REL-{uuid.uuid4()}", "dataset_id": manifest["dataset_id"],
            "run_id": manifest["run_id"], "engine_version": manifest["engine_version"],
            "dataset_hash": manifest["dataset_hash"],
            "published_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "validation_profile": "FOUNDATION", "validation_status": "PASS",
        }
        temp = published / f".{uuid.uuid4().hex}.json"
        temp.write_text(json.dumps(pointer, indent=2), encoding="utf-8")
        os.replace(temp, published / "current_release.json")
    except OSError as exc:
        raise PublicationError(str(exc)) from exc
    return pointer
