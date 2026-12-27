"""G2-09, G2-11, G2-12, G2-13: controlled fixtures; G2-12/13 also check the real run."""
import datetime as dt

from .. import config
from ..ingestion.validation import result
from ..orchestration.pipeline import compute

ONSET_DAY = 59
FIXTURE_VERSION = "0.2.0"


def _variant(cfg, interventions: bool, seed_offset=0, **generative):
    raw = cfg.model_dump(mode="json")
    start = cfg.calendar.start_date
    onset = (start + dt.timedelta(ONSET_DAY)).isoformat()
    raw["calendar"]["end_date"] = (start + dt.timedelta(119)).isoformat()
    raw["population"]["customers"] = 40
    raw["execution"]["seed"] += seed_offset
    raw["generative"].update(generative)
    items = raw["scenario"]["interventions"] or [{
        "intervention_id": "FIXTURE", "target": "realized_price", "mechanism": "multiplicative",
        "magnitude": 0.08, "start_date": onset, "end_date": None, "scope": {"type": "global"}}]
    for i in items:
        i["start_date"], i["end_date"] = onset, None
    raw["scenario"]["scenario_id"] = "FIXTURE"
    raw["scenario"]["interventions"] = items if interventions else []
    return config.build(raw)


def run(cfg) -> dict:
    base = compute(_variant(cfg, False))
    treated = compute(_variant(cfg, True))
    reseeded = compute(_variant(cfg, False, seed_offset=1))
    g = cfg.generative
    noisy_cost = compute(_variant(cfg, False, cost_noise_sigma=g.cost_noise_sigma + 0.08))
    noisy_price = compute(_variant(cfg, False, price_noise_sigma=g.price_noise_sigma + 0.08))
    reweighted = compute(_variant(cfg, False, demand_weight_sigma=g.demand_weight_sigma + 1.0))
    onset = cfg.calendar.start_date + dt.timedelta(ONSET_DAY)
    facts = lambda b: b["tables"]["fact_transactions"]
    pre = lambda b: [r for r in facts(b) if r["event_date"] < onset]
    without = lambda b, *cols: [{k: v for k, v in r.items() if k not in cols} for r in facts(b)]
    product = ("product_id", "net_revenue", "cogs")
    isolated = all(
        without(base, *cols) == without(other, *cols) and facts(base) != facts(other)
        for other, cols in ((noisy_cost, ("cogs",)), (noisy_price, ("net_revenue",)),
                            (reweighted, product)))
    populations = all(base["table_hashes"][t] == treated["table_hashes"][t]
                      for t in ("dim_product", "dim_customer"))
    return {
        "G2-09": result(0 if base["dataset_id"] != reseeded["dataset_id"] else 1),
        "G2-11": result(0 if isolated else 1),
        "G2-12": result(0 if pre(base) and pre(base) == pre(treated) else 1),
        "G2-13": result(0 if populations and pre(base) == pre(treated) else 1),
    }


def against_baseline(candidate: dict, table_hashes: dict, cfg) -> dict:
    """Run-level G2-12/13: real artifact vs a full-scale S00 with the same seed and config."""
    raw = cfg.model_dump(mode="json")
    raw["execution"]["scenario_id"] = raw["scenario"]["scenario_id"] = "S00"
    raw["scenario"]["interventions"], raw["scenario"]["expected_phenomena"] = [], []
    base = compute(config.build(raw))
    onset = min(i.start_date for i in cfg.scenario.interventions)
    expected = [r for r in base["tables"]["fact_transactions"] if r["event_date"] < onset]
    actual = [{k: v for k, v in r.items() if k != "dataset_id"}
              for r in candidate["fact_transactions"] if r["event_date"] < onset]
    populations = all(base["table_hashes"][t] == table_hashes[t]
                      for t in ("dim_product", "dim_customer"))
    same = expected == actual
    note = f"{len(expected)} pre-intervention rows compared, onset {onset}"
    return {"G2-12": result(0 if same else 1, note),
            "G2-13": result(0 if same and populations else 1, note)}
