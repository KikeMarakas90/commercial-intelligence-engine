"""Turns interventions into day (x product) multiplier matrices; builds ground truth."""
import datetime as dt

import numpy as np

from ..config import Resolved


def multipliers(cfg: Resolved, days: list[dt.date], product_ids: list[str],
                category_ids: list[str]) -> dict[str, np.ndarray]:
    shape = (len(days), len(product_ids))
    out = {t: np.ones(shape) for t in ("unit_cost", "realized_price", "product_mix")}
    out["demand_intensity"] = np.ones(len(days))
    for i in cfg.scenario.interventions:
        when = np.array([i.start_date <= d <= (i.end_date or dt.date.max) for d in days])
        factor = 1.0 + i.magnitude
        if i.target == "demand_intensity":
            out[i.target][when] *= factor
            continue
        if i.scope.type == "global":
            who = np.ones(len(product_ids), dtype=bool)
        else:
            ids = category_ids if i.scope.type == "category" else product_ids
            who = np.isin(ids, i.scope.members)
        out[i.target][np.ix_(when, who)] *= factor
    return out


def ground_truth(cfg: Resolved, config_hash: str, product_ids, category_ids) -> list[dict]:
    """CT-009. scope_members lists the affected entities."""
    records = []
    for i in cfg.scenario.interventions:
        if i.scope.type == "global":
            members = list(product_ids)
        elif i.scope.type == "product":
            members = sorted(i.scope.members)
        else:
            members = [p for p, c in zip(product_ids, category_ids) if c in i.scope.members]
        records.append({
            "intervention_id": i.intervention_id,
            "scenario_id": cfg.scenario.scenario_id,
            "target_variable": i.target,
            "mechanism": i.mechanism,
            "magnitude": i.magnitude,
            "effective_start": i.start_date.isoformat(),
            "effective_end": i.end_date.isoformat() if i.end_date else None,
            "scope_type": i.scope.type,
            "scope_members": members,
            "configuration_hash": config_hash,
        })
    return records
