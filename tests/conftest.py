import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cie import config  # noqa: E402
from cie.orchestration.pipeline import compute  # noqa: E402


def small(scenario="S00", seed=42, **sections):
    """Fast fixture: 8 products, 40 customers, 4 months, onset 2023-03-01."""
    raw = config.resolve(ROOT / "config", scenario, seed).model_dump(mode="json")
    raw["calendar"]["end_date"] = "2023-04-30"
    raw["population"].update(products=8, customers=40)
    for i in raw["scenario"]["interventions"]:
        i["start_date"] = "2023-03-01"
    for name, values in sections.items():
        raw[name].update(values)
    return config.build(raw)


@pytest.fixture(scope="session")
def built():
    cache = {}

    def get(scenario="S00", seed=42):
        if (scenario, seed) not in cache:
            cache[scenario, seed] = compute(small(scenario, seed))
        return cache[scenario, seed]
    return get
