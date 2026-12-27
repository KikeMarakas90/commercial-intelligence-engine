"""Foundation pipeline, steps P01-P10."""
import datetime as dt
import json
import platform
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


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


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

    def load(self, run_id: str):
        path = self.manifest_path(run_id)
        if not run_id.startswith("RUN-") or Path(run_id).name != run_id or not path.is_file():
            raise config.ConfigError(f"unknown run_id: {run_id}")
        manifest = json.loads(path.read_text(encoding="utf-8"))
        cfg_path = self.root / "experiments" / "results" / run_id / "resolved_config.json"
        cfg = config.build(json.loads(cfg_path.read_text(encoding="utf-8")))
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
        versions = _versions()
        lock = self.root / "requirements.lock"
        lock = lock if lock.is_file() else PROJECT_ROOT / "requirements.lock"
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
            "runtime": {"python_version": platform.python_version(), "numpy_version": versions["numpy"],
                        "platform": platform.platform(), "packages": versions,
                        "lock_check": lock_report(lock)},
            "started_at": started, "completed_at": None,
            "validation": {"G1": "NOT_EXECUTED", "G2": "NOT_EXECUTED", "G3": "NOT_APPLICABLE",
                           "G4": "NOT_APPLICABLE", "G5": "NOT_APPLICABLE", "G6": "NOT_APPLICABLE"},
            "publication_status": "NOT_PUBLISHED",
        }
        write_json(self.manifest_path(run_id), manifest)
        self.verify(run_id)                                                           # P07-P09
        if publish:                                                                   # P10
            try:
                self.publish(run_id)
            except publication.PublicationError:
                pass   # status is recorded in the manifest
        return run_id

    def verify(self, run_id: str) -> dict:
        manifest, cfg, staging = self.load(run_id)
        reports = {"G1": foundation.g1(staging, manifest, cfg), "G2": foundation.g2(staging, manifest, cfg)}
        for gate, checks in reports.items():
            manifest["validation"][gate] = foundation.gate_status(checks)
            write_json(self.root / "experiments" / "results" / run_id / f"{gate}.json",
                       {"run_id": run_id, "gate": gate, "status": manifest["validation"][gate],
                        "executed_at": now(), "checks": checks})
        manifest["completed_at"] = now()
        write_json(self.manifest_path(run_id), manifest)
        return reports

    def publish(self, run_id: str):
        manifest, _, staging = self.load(run_id)
        try:
            pointer = publication.publish(self.root, manifest, staging)
        except publication.PublicationError:
            manifest["publication_status"] = "REJECTED"
            write_json(self.manifest_path(run_id), manifest)
            raise
        manifest["publication_status"] = "PUBLISHED"
        write_json(self.manifest_path(run_id), manifest)
        return pointer
