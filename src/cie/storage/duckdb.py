"""Parquet + DuckDB adapter. Optional imports: absence is reported, never simulated."""
import importlib.util
from pathlib import Path

from ..contracts import TABLES

SCHEMA_SQL = Path(__file__).with_name("schema.sql")
_ARROW = {"str": "string", "date": "date32", "dec4": (18, 4), "dec2": (20, 2)}


def available() -> bool:
    return all(importlib.util.find_spec(m) for m in ("duckdb", "pyarrow"))


def write(directory: Path, tables: dict, dataset_id: str) -> None:
    import duckdb
    import pyarrow as pa
    import pyarrow.parquet as pq

    def arrow_type(kind):
        t = _ARROW[kind]
        return pa.decimal128(*t) if isinstance(t, tuple) else getattr(pa, t)()

    con = duckdb.connect(str(directory / "foundation.duckdb"))
    try:
        con.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
        for name, spec in TABLES.items():
            schema = pa.schema([(n, arrow_type(k)) for n, k in spec.columns])
            rows = [{"dataset_id": dataset_id, **r} for r in tables[name]]
            path = directory / f"{name}.parquet"
            pq.write_table(pa.Table.from_pylist(rows, schema=schema), path)
            source = "read_parquet(?)"
            if name == "fact_transactions":
                con.execute(f"INSERT INTO canonical.{name} SELECT * FROM {source}", [str(path)])
            else:
                con.execute(f"CREATE TABLE canonical.{name} AS SELECT * FROM {source}", [str(path)])
            con.execute(f"CREATE VIEW published.{name} AS SELECT * FROM canonical.{name}")
        con.execute("CREATE TABLE metadata.dataset AS SELECT * FROM canonical.dim_dataset")
    finally:
        con.close()


def read_parquet(directory: Path) -> dict:
    import pyarrow.parquet as pq
    return {n: pq.read_table(directory / f"{n}.parquet").to_pylist() for n in TABLES}


def read_duckdb(directory: Path) -> dict:
    import duckdb
    con = duckdb.connect(str(directory / "foundation.duckdb"), read_only=True)
    try:
        out = {}
        for name, spec in TABLES.items():
            rows = con.execute(f"SELECT {', '.join(spec.names)} FROM canonical.{name}").fetchall()
            out[name] = [dict(zip(spec.names, r)) for r in rows]
        return out
    finally:
        con.close()
