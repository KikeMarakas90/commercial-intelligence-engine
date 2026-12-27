"""Strict configuration: defaults -> scenario -> authorized overrides -> resolved."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ConfigError(ValueError):
    pass


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Execution(Strict):
    mode: Literal["synthetic"]
    seed: int = Field(ge=0)
    scenario_id: str


class Calendar(Strict):
    start_date: dt.date
    end_date: dt.date
    frequency: Literal["daily"]

    @model_validator(mode="after")
    def ordered(self):
        if self.end_date < self.start_date:
            raise ValueError("end_date precedes start_date")
        return self


class Population(Strict):
    products: int = Field(gt=0, le=9999)
    categories: int = Field(gt=0, le=999)
    customers: int = Field(gt=0, le=100_000)
    regions: int = Field(gt=0, le=999)
    channels: int = Field(gt=0, le=999)

    @model_validator(mode="after")
    def categories_populated(self):
        if self.categories > self.products:
            raise ValueError("categories cannot exceed products")
        return self


class Commercial(Strict):
    currency_code: str
    uom_code: str
    price_min: float = Field(gt=0)
    price_max: float = Field(gt=0)
    cost_ratio_min: float = Field(ge=0)
    cost_ratio_max: float = Field(ge=0)
    weekly_purchase_probability: float = Field(gt=0, lt=1)
    mean_order_units: float = Field(ge=1, le=1000)

    @model_validator(mode="after")
    def ranges(self):
        if self.price_min > self.price_max or self.cost_ratio_min > self.cost_ratio_max:
            raise ValueError("min exceeds max")
        return self


class Generative(Strict):
    initial_customer_share: float = Field(ge=0, le=1)
    propensity_gamma_shape: float = Field(gt=0)
    order_size_gamma_shape: float = Field(gt=0)
    demand_weight_sigma: float = Field(ge=0)
    preference_sigma: float = Field(ge=0)
    price_noise_sigma: float = Field(ge=0)
    cost_noise_sigma: float = Field(ge=0)
    segments: int = Field(gt=0)


class Seasonality(Strict):
    enabled: bool
    annual_amplitude: float = Field(ge=0, lt=1)


class Validation(Strict):
    strict_schema: Literal[True]
    enforce_referential_integrity: Literal[True]
    require_reproducibility: Literal[True]


class Storage(Strict):
    format: Literal["parquet"]
    database: Literal["duckdb"]
    preserve_last_valid_release: Literal[True]


class Scope(Strict):
    type: Literal["global", "category", "product"]
    members: list[str] = []

    @model_validator(mode="after")
    def members_match_type(self):
        if (self.type == "global") == bool(self.members):
            raise ValueError("global scope takes no members; other scopes require them")
        return self


class Intervention(Strict):
    intervention_id: str
    target: Literal["unit_cost", "realized_price", "demand_intensity", "product_mix"]
    mechanism: Literal["multiplicative"]
    magnitude: float = Field(gt=-1)
    start_date: dt.date
    end_date: dt.date | None
    scope: Scope

    @model_validator(mode="after")
    def coherent(self):
        if self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date precedes start_date")
        if self.target == "demand_intensity" and self.scope.type != "global":
            raise ValueError("demand_intensity supports global scope only in 0.1.0")
        if self.target == "product_mix" and self.scope.type == "global":
            raise ValueError("a global product_mix intervention has no effect")
        return self


class Scenario(Strict):
    scenario_id: str
    scenario_version: str
    name: str
    description: str
    interventions: list[Intervention]
    expected_phenomena: list[str]


class Resolved(Strict):
    specification_version: str
    engine_version: str
    execution: Execution
    calendar: Calendar
    population: Population
    commercial: Commercial
    generative: Generative
    seasonality: Seasonality
    validation: Validation
    storage: Storage
    scenario: Scenario

    @model_validator(mode="after")
    def interventions_valid(self):
        items = self.scenario.interventions
        if self.scenario.scenario_id == "S00" and items:
            raise ValueError("S00 must not declare interventions")
        ids = [i.intervention_id for i in items]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate intervention_id")
        known = {
            "category": {f"CAT-{k:03d}" for k in range(1, self.population.categories + 1)},
            "product": {f"PRD-{k:04d}" for k in range(1, self.population.products + 1)},
        }
        for i in items:
            if i.scope.type != "global" and not set(i.scope.members) <= known[i.scope.type]:
                raise ValueError(f"{i.intervention_id}: unknown scope members")
        # INT-R06: same target with overlapping windows is rejected, whatever the scope.
        for n, a in enumerate(items):
            for b in items[n + 1:]:
                if (a.target == b.target
                        and a.start_date <= (b.end_date or dt.date.max)
                        and b.start_date <= (a.end_date or dt.date.max)):
                    raise ValueError(f"conflicting interventions on {a.target}")
        return self


def load_yaml(path: Path) -> dict:
    if not path.is_file():
        raise ConfigError(f"configuration file not found: {path}")
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def build(raw: dict) -> Resolved:
    try:
        return Resolved.model_validate(raw)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def resolve(config_dir: Path, scenario_id: str, seed: int | None = None) -> Resolved:
    raw = load_yaml(config_dir / "defaults.yaml")
    scenario = load_yaml(config_dir / "scenarios" / f"{scenario_id}.yaml")
    if scenario.get("scenario_id") != scenario_id:
        raise ConfigError("scenario_id does not match file name")
    raw["scenario"] = scenario
    raw.setdefault("execution", {})["scenario_id"] = scenario_id
    if seed is not None:
        raw["execution"]["seed"] = seed
    return build(raw)
