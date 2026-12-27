"""Data contract validator (C05): data checks G1-01 .. G1-16 and G1-18."""
import datetime as dt
from collections import Counter
from decimal import Decimal

from ..contracts import TABLES

PASS, FAIL, SKIP = "PASS", "FAIL", "NOT_EXECUTED"
_PY = {"str": str, "date": dt.date, "dec4": Decimal, "dec2": Decimal}
_PRIVATE = ("latent", "propensity", "intervention", "scenario", "acquisition", "expected_",
            "magnitude", "order_lambda", "preference_", "base_price", "base_unit_cost")


def result(failures: int, detail: str = "") -> dict:
    return {"status": PASS if failures == 0 else FAIL, "violations": failures, "detail": detail}


def check_data(tables: dict, dataset_id: str, cfg) -> dict[str, dict]:
    """tables: rows carrying dataset_id."""
    facts = tables.get("fact_transactions", [])
    rows = [(n, r) for n in TABLES for r in tables.get(n, [])]
    schema = sum(set(r) != set(TABLES[n].names) for n, r in rows) + sum(n not in tables for n in TABLES)
    types = sum(not isinstance(r.get(c), _PY[k]) for n, r in rows for c, k in TABLES[n].columns)
    out = {"G1-01": result(schema), "G1-02": result(types)}

    def dupes(name):
        spec = TABLES[name]
        keys = Counter((r.get("dataset_id"), *(r.get(k) for k in spec.key)) for r in tables.get(name, []))
        return sum(v - 1 for v in keys.values())

    out["G1-03"] = result(dupes("fact_transactions"))
    out["G1-04"] = result(sum(dupes(n) for n in TABLES if n != "fact_transactions"))

    def keys(name, col):
        return {(r.get("dataset_id"), r.get(col)) for r in tables.get(name, [])}

    def orphans(child, fk, parent, pk):
        known = keys(parent, pk)
        return sum((r.get("dataset_id"), r.get(fk)) not in known for r in tables.get(child, []))

    fact = "fact_transactions"
    out["G1-05"] = result(orphans(fact, "product_id", "dim_product", "product_id")
                          + orphans("dim_product", "category_id", "dim_category", "category_id"))
    out["G1-06"] = result(orphans(fact, "customer_id", "dim_customer", "customer_id"))
    out["G1-07"] = result(
        orphans(fact, "region_id", "dim_region", "region_id")
        + orphans(fact, "channel_id", "dim_channel", "channel_id")
        + orphans("dim_customer", "region_id", "dim_region", "region_id")
        + orphans("dim_customer", "preferred_channel_id", "dim_channel", "channel_id"))

    start, end = cfg.calendar.start_date, cfg.calendar.end_date
    calendar = keys("dim_date", "event_date")
    out["G1-08"] = result(sum(
        not isinstance(r.get("event_date"), dt.date) or not start <= r["event_date"] <= end
        or (r.get("dataset_id"), r["event_date"]) not in calendar for r in facts))

    def bad(col, ok):
        return sum(not isinstance(r.get(col), Decimal) or not ok(r[col]) for r in facts)

    out["G1-09"] = result(bad("units", lambda v: v > 0))
    out["G1-10"] = result(bad("net_revenue", lambda v: v > 0))
    # CT-001 and the SQL contract allow COGS = 0; "nulos" is read as NULL, not zero.
    out["G1-11"] = result(bad("cogs", lambda v: v >= 0))
    out["G1-12"] = result(sum(r.get("currency_code") != cfg.commercial.currency_code for r in facts))
    out["G1-13"] = result(sum(r.get("uom_code") != cfg.commercial.uom_code for r in facts)
                          + sum(r.get("uom_code") != cfg.commercial.uom_code
                                for r in tables.get("dim_product", [])))
    out["G1-14"] = result(sum(r.get("dataset_id") != dataset_id for _, r in rows))
    p = cfg.population
    expected = {"dim_product": p.products, "dim_customer": p.customers, "dim_region": p.regions,
                "dim_channel": p.channels, "dim_category": p.categories, "dim_dataset": 1,
                "dim_date": (end - start).days + 1}
    out["G1-15"] = result(sum(len(tables.get(n, [])) != v for n, v in expected.items()))
    out["G1-16"] = result(0 if facts else 1)
    leaked = sorted({c for _, r in rows for c in r if any(t in c.lower() for t in _PRIVATE)})
    out["G1-18"] = result(len(leaked), ",".join(leaked))
    return out
