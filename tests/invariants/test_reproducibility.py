import datetime as dt

from conftest import small

from cie.orchestration.pipeline import compute
from cie.simulation import behavior
from cie.storage import hashing

ONSET = dt.date(2023, 3, 1)


def facts(b):
    return b["tables"]["fact_transactions"]


def by_opportunity(b):
    return {(r["customer_id"], r["event_date"]): r for r in facts(b)}


def test_ft004_ft019_ft025_repeat_is_identical(built):
    a, b = built(), compute(small())
    for k in ("config_hash", "table_hashes", "dataset_id", "ground_truth_hash"):
        assert a[k] == b[k]


def test_g2_09_seed_sensitivity(built):
    assert built()["dataset_id"] != built(seed=43)["dataset_id"]


def test_ft018_g2_10_row_order_irrelevant(built):
    b = built()
    shuffled = {n: rows[::-1] for n, rows in b["tables"].items()}
    assert hashing.table_hashes(shuffled) == b["table_hashes"]


def test_g2_11_stream_independence(built):
    """Changing cost noise alters COGS only."""
    a = facts(built())
    b = facts(compute(small(generative={"cost_noise_sigma": 0.10})))
    strip = lambda rows: [{k: v for k, v in r.items() if k != "cogs"} for r in rows]
    assert strip(a) == strip(b)
    assert [r["cogs"] for r in a] != [r["cogs"] for r in b]


def test_ft014_ft026_g2_12_g2_13_preintervention_equivalence(built):
    base = built()
    for s in ("S01", "S02", "S03", "S08-A"):
        other = built(s)
        pre = lambda b: [r for r in facts(b) if r["event_date"] < ONSET]
        assert pre(base) == pre(other), s
        for t in ("dim_product", "dim_customer"):
            assert base["table_hashes"][t] == other["table_hashes"][t]


def test_s01_price_only(built):
    a, b = by_opportunity(built()), by_opportunity(built("S01"))
    assert a.keys() == b.keys()
    for k, r in a.items():
        s = b[k]
        assert (r["units"], r["product_id"], r["cogs"]) == (s["units"], s["product_id"], s["cogs"])
        if k[1] >= ONSET:
            assert abs(s["net_revenue"] / r["net_revenue"] - behavior.Decimal("1.08")) < behavior.Decimal("0.001")


def test_s02_s08_demand_is_nested(built):
    base = by_opportunity(built()).keys()
    assert by_opportunity(built("S02")).keys() < base
    assert base < by_opportunity(built("S08-A")).keys()


def test_ft015_mix_scope(built):
    a, b = by_opportunity(built()), by_opportunity(built("S03"))
    category = {p["product_id"]: p["category_id"] for p in built()["tables"]["dim_product"]}
    assert a.keys() == b.keys()
    moved = [(category[a[k]["product_id"]], category[b[k]["product_id"]]) for k in a
             if a[k]["product_id"] != b[k]["product_id"]]
    count = lambda rows: sum(category[r["product_id"]] == "CAT-001" for r in rows.values())
    assert moved and count(b) > count(a)


def test_ft027_cost_independent_of_price():
    raw = small("S01").model_dump(mode="json")
    from cie import config
    raw["scenario"]["interventions"][0]["target"] = "unit_cost"
    a, b = facts(compute(small())), facts(compute(config.build(raw)))
    assert [r["net_revenue"] for r in a] == [r["net_revenue"] for r in b]
    assert [r["cogs"] for r in a] != [r["cogs"] for r in b]
