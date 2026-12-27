"""Parquet + DuckDB adapter. Optional imports: absence is reported, never simulated."""
import importlib.util
from pathlib import Path

from ..contracts import TABLES

SCHEMA_SQL = Path(__file__).with_name("schema.sql")
_ARROW = {"str": "string", "date": "date32", "dec4": (18, 4), "dec2": (20, 2)}
_DUCKDB = {"str": "VARCHAR", "date": "DATE", **{
    kind: f"DECIMAL({value[0]},{value[1]})"
    for kind, value in _ARROW.items() if isinstance(value, tuple)
}}


def _arrow_type(kind):
    import pyarrow as pa
    t = _ARROW[kind]
    return pa.decimal128(*t) if isinstance(t, tuple) else getattr(pa, t)()


def available() -> bool:
    return all(importlib.util.find_spec(m) for m in ("duckdb", "pyarrow"))


def write(directory: Path, tables: dict, dataset_id: str) -> None:
    import duckdb
    import pyarrow as pa
    import pyarrow.parquet as pq

    con = duckdb.connect(str(directory / "foundation.duckdb"))
    try:
        con.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
        for name, spec in TABLES.items():
            schema = pa.schema([(n, _arrow_type(k)) for n, k in spec.columns])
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
    out = {}
    for name, spec in TABLES.items():
        path = directory / f"{name}.parquet"
        if not path.is_file():
            raise FileNotFoundError(path)
        parquet = pq.ParquetFile(path)
        if tuple(parquet.schema_arrow.names) != spec.names:
            raise ValueError(f"{path.name}: unexpected columns")
        for field, (name_, kind) in zip(parquet.schema_arrow, spec.columns, strict=True):
            expected = _arrow_type(kind)
            if field.type != expected:
                raise ValueError(f"{path.name}.{name_}: expected {expected}, got {field.type}")
        out[name] = parquet.read().to_pylist()
    return out


def read_duckdb(directory: Path, schema: str = "canonical") -> dict:
    import duckdb
    if schema not in {"canonical", "published"}:
        raise ValueError(f"unsupported schema: {schema}")
    path = directory / "foundation.duckdb"
    if not path.is_file():
        raise FileNotFoundError(path)
    con = duckdb.connect(str(path), read_only=True)
    try:
        out = {}
        for name, spec in TABLES.items():
            described = con.execute(f"DESCRIBE SELECT * FROM {schema}.{name}").fetchall()
            columns = tuple(row[0] for row in described)
            if columns != spec.names:
                raise ValueError(f"{schema}.{name}: unexpected columns {columns}")
            for row, (column, kind) in zip(described, spec.columns, strict=True):
                expected = _DUCKDB[kind]
                if row[1] != expected:
                    raise ValueError(f"{schema}.{name}.{column}: expected {expected}, got {row[1]}")
            rows = con.execute(
                f"SELECT {', '.join(spec.names)} FROM {schema}.{name}").fetchall()
            out[name] = [dict(zip(spec.names, r)) for r in rows]
        return out
    finally:
        con.close()


def read_published(directory: Path) -> dict:
    """Reads the public consumer views through a read-only DuckDB connection."""
    return read_duckdb(directory, schema="published")
