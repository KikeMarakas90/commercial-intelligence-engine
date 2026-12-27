"""Stable, independently keyed random substreams (spec 7.2)."""
from numpy.random import PCG64, Generator, SeedSequence

STREAM_VERSION = "0.1.0"
STREAM_IDS = {
    "product_population": 1,
    "customer_population": 2,
    "customer_acquisition": 3,
    "purchase_occurrence": 4,
    "order_quantity": 5,
    "product_selection": 6,
    "price_variability": 7,
    "cost_variability": 8,
    "customer_lifecycle": 9,      # reserved (S04)
    "transient_anomalies": 10,    # reserved
}


def get_rng(master_seed: int, stream: str) -> Generator:
    sequence = SeedSequence(entropy=master_seed, spawn_key=(STREAM_IDS[stream],))
    return Generator(PCG64(sequence))
