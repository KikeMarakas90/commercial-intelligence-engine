"""Persistent product and customer populations. Latent attributes stay private."""
from dataclasses import dataclass

import numpy as np

from ..config import Resolved
from .random_streams import get_rng


@dataclass
class Products:
    ids: list[str]
    category: np.ndarray
    base_price: np.ndarray
    base_cost: np.ndarray
    weight: np.ndarray


@dataclass
class Customers:
    ids: list[str]
    segment: np.ndarray
    region: np.ndarray
    channel: np.ndarray
    acquisition_day: np.ndarray    # latent
    propensity: np.ndarray         # latent, mean-1 multiplier
    order_lambda: np.ndarray       # latent, Poisson parameter
    preference: np.ndarray         # latent, customer x category


def products(cfg: Resolved) -> Products:
    n, c = cfg.population.products, cfg.commercial
    rng = get_rng(cfg.execution.seed, "product_population")
    price = np.round(rng.uniform(c.price_min, c.price_max, n), 2)
    ratio = rng.uniform(c.cost_ratio_min, c.cost_ratio_max, n)
    weight = rng.lognormal(0.0, cfg.generative.demand_weight_sigma, n)
    return Products([f"PRD-{i:04d}" for i in range(1, n + 1)],
                    np.arange(n) % cfg.population.categories,
                    price, price * ratio, weight)


def customers(cfg: Resolved, horizon_days: int) -> Customers:
    n, g, p = cfg.population.customers, cfg.generative, cfg.population
    rng = get_rng(cfg.execution.seed, "customer_population")
    # Segment is drawn independently of latent behaviour so it cannot leak ground truth.
    segment = rng.integers(0, g.segments, n)
    region = rng.integers(0, p.regions, n)
    channel = rng.integers(0, p.channels, n)
    propensity = rng.gamma(g.propensity_gamma_shape, 1 / g.propensity_gamma_shape, n)
    size = rng.gamma(g.order_size_gamma_shape, 1 / g.order_size_gamma_shape, n)
    lam = (cfg.commercial.mean_order_units - 1) * size
    preference = rng.lognormal(0.0, g.preference_sigma, (n, p.categories))
    acq_rng = get_rng(cfg.execution.seed, "customer_acquisition")
    initial = acq_rng.random(n) < g.initial_customer_share
    day = np.where(initial, 0, acq_rng.integers(0, horizon_days, n))
    return Customers([f"CUS-{i:06d}" for i in range(1, n + 1)],
                     segment, region, channel, day, propensity, lam, preference)
