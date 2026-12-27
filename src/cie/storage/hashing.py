"""Canonical serialization v0.1.0 and logical hashing.

Row = compact JSON array (UTF-8, LF) in contract column order, dataset_id excluded;
dates ISO 8601, decimals fixed-scale strings, null = JSON null; rows sorted by key.
"""
import datetime as dt
import hashlib
import json
from decimal import Decimal

from ..contracts import TABLES

CANON_VERSION = "0.1.0"
_SCALE = {"dec4": Decimal("0.0001"), "dec2": Decimal("0.01")}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def _value(v, kind):
    if v is None:
        return None
    if kind == "date":
        return v.isoformat()
    if kind in _SCALE:
        q = v.quantize(_SCALE[kind])
        if q != v:
            raise ValueError(f"value {v} exceeds the {kind} scale")
        return format(q, "f")
    return v


def table_payload(name: str, rows: list[dict]) -> bytes:
    spec = TABLES[name]
    cols = [(n, k) for n, k in spec.columns if n != "dataset_id"]
    ordered = sorted(rows, key=lambda r: tuple(str(r[k]) for k in spec.key))
    return b"".join(json.dumps([_value(r[n], k) for n, k in cols], ensure_ascii=False,
                               separators=(",", ":")).encode("utf-8") + b"\n" for r in ordered)


def parse_payload(name: str, payload: bytes) -> list[dict]:
    cols = [(n, k) for n, k in TABLES[name].columns if n != "dataset_id"]
    rows = []
    for line in payload.decode("utf-8").splitlines():
        row = {}
        for (n, k), v in zip(cols, json.loads(line), strict=True):
            if v is not None and k == "date":
                v = dt.date.fromisoformat(v)
            elif v is not None and k in _SCALE:
                v = Decimal(v)
            row[n] = v
        rows.append(row)
    return rows


def table_hashes(tables: dict) -> dict[str, str]:
    return {name: sha256(table_payload(name, tables[name])) for name in TABLES}


def dataset_hash(hashes: dict[str, str]) -> str:
    return sha256(canonical_json({"canonicalization_version": CANON_VERSION, "tables": hashes}))
