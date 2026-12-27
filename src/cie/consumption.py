"""Consumption gateway (C15): read-only access to the published release."""
import json
from pathlib import Path

from .contracts import TABLES


def current_release(root: Path) -> dict | None:
    path = Path(root) / "data" / "published" / "current_release.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def run_history(root: Path, manifests: list[dict]) -> list[dict]:
    """publication_status is historical; is_current_release comes from the pointer."""
    release = current_release(root)
    current = release["run_id"] if release else None
    keys = ("run_id", "scenario_id", "seed", "started_at", "publication_status")
    return [{"is_current_release": m["run_id"] == current, **{k: m[k] for k in keys}}
            for m in manifests]


def read_published(root: Path, table: str, limit: int = 500) -> list[dict]:
    """Queries the published snapshot through a read-only DuckDB connection."""
    if table not in TABLES:
        raise ValueError(f"unknown table: {table}")
    release = current_release(root)
    if release is None:
        return []
    import duckdb
    path = Path(root) / "data" / "canonical" / release["dataset_id"] / "foundation.duckdb"
    spec = TABLES[table]
    con = duckdb.connect(str(path), read_only=True)
    try:
        rows = con.execute(
            f"SELECT {', '.join(spec.names)} FROM published.{table} "
            f"ORDER BY {', '.join(spec.key)} LIMIT ?", [int(limit)]).fetchall()
    finally:
        con.close()
    return [dict(zip(spec.names, r)) for r in rows]
