import copy
from decimal import Decimal

import pytest
from conftest import ROOT, small

from cie import config
from cie.ingestion.validation import check_data
from cie.simulation.behavior import line_amounts
from cie.simulation.random_streams import get_rng


def raw():
    return small("S08-A").model_dump(mode="json")


def test_ft001_valid_configuration():
    for s in ("S00", "S01", "S02", "S03", "S08-A"):
        assert config.resolve(ROOT / "config", s).scenario.scenario_id == s


def test_ft002_unknown_field_rejected():
    r = raw()
    r["population"]["prodcuts"] = 3
    with pytest.raises(config.ConfigError):
        config.build(r)


def test_ft003_invalid_probability_rejected():
    r = raw()
    r["commercial"]["weekly_purchase_probability"] = 1.5
    with pytest.raises(config.ConfigError):
        config.build(r)


def test_ft005_streams_independent():
    a = get_rng(42, "cost_variability").random(5)
    get_rng(42, "price_variability").random(1000)
    assert (a == get_rng(42, "cost_variability").random(5)).all()
    assert (a != get_rng(42, "price_variability").random(5)).any()


def test_ft016_conflicting_interventions_rejected():
    r = raw()
    dup = copy.deepcopy(r["scenario"]["interventions"][0])
    dup["intervention_id"] = "INT-X"
    r["scenario"]["interventions"].append(dup)
    with pytest.raises(config.ConfigError, match="conflicting"):
        config.build(r)


def test_ft017_baseline_has_no_interventions(built):
    assert built()["truth"]["interventions"] == []


def test_reference_case_8_4():
    rev0, cogs0 = line_amounts(10_000, 100.0, 60.0)
    rev1, cogs1 = line_amounts(11_000, 102.0, 69.0)
    assert (rev1, cogs1) == (Decimal("1122000.00"), Decimal("759000.00"))
    assert (rev1 - cogs1) - (rev0 - cogs0) == Decimal("-37000.00")
    volume = Decimal(1000) * 40
    price, cost = Decimal(11000) * 2, Decimal(11000) * -9
    assert volume + price + cost == Decimal("-37000")


# ---- negative testing: the validator must reject bad data ----
def candidate(built):
    b = built()
    return {n: [{"dataset_id": b["dataset_id"], **r} for r in rows]
            for n, rows in b["tables"].items()}, b["dataset_id"]


def checks(tables, ds):
    return check_data(tables, ds, small())


def test_ft007_valid_dataset_passes(built):
    assert {c["status"] for c in checks(*candidate(built)).values()} == {"PASS"}


@pytest.mark.parametrize("check,column,value", [
    ("G1-05", "product_id", "PRD-9999"),                    # FT-009
    ("G1-06", "customer_id", "CUS-999999"),                 # FT-010
    ("G1-08", "event_date", __import__("datetime").date(2030, 1, 1)),  # FT-011
    ("G1-09", "units", Decimal("-1.0000")),                 # FT-012
    ("G1-10", "net_revenue", Decimal("0.00")),
    ("G1-11", "cogs", None),
    ("G1-14", "dataset_id", "DS-other"),
])
def test_fault_injection(built, check, column, value):
    tables, ds = candidate(built)
    tables["fact_transactions"][0][column] = value
    assert checks(tables, ds)[check]["status"] == "FAIL"


def test_ft008_duplicate_transaction_rejected(built):
    tables, ds = candidate(built)
    tables["fact_transactions"].append(dict(tables["fact_transactions"][0]))
    assert checks(tables, ds)["G1-03"]["status"] == "FAIL"


def test_ft013_negative_margin_permitted(built):
    tables, ds = candidate(built)
    row = tables["fact_transactions"][0]
    row["cogs"] = row["net_revenue"] * 3
    assert {c["status"] for c in checks(tables, ds).values()} == {"PASS"}


@pytest.mark.parametrize("value,expected", [("0.00", "PASS"), ("-10.00", "FAIL")])
def test_g1_11_zero_and_negative_cogs(built, value, expected):
    tables, ds = candidate(built)
    tables["fact_transactions"][0]["cogs"] = Decimal(value)
    assert checks(tables, ds)["G1-11"]["status"] == expected


def test_ft022_private_field_detected(built):
    tables, ds = candidate(built)
    tables["dim_customer"][0]["propensity"] = "1.0"
    assert checks(tables, ds)["G1-18"]["status"] == "FAIL"
