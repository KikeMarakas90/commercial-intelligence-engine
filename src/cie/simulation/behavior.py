"""Transaction generation with common random numbers.

Every random realization is preallocated per (day, customer) or (day, product)
BEFORE interventions are applied, so scenarios sharing a seed are comparable.
"""
import datetime as dt
from decimal import ROUND_HALF_EVEN, Decimal

import numpy as np

from .. import __version__
from ..config import Resolved
from ..contracts import SCHEMA_VERSION
from . import interventions, population
from .random_streams import get_rng

CENT = Decimal("0.01")
UNIT = Decimal("0.0001")


def line_amounts(units: int, price: float, unit_cost: float) -> tuple[Decimal, Decimal]:
    """ROUND_HALF_EVEN at transaction-line level (spec 7.7)."""
    q = Decimal(units)
    return ((q * Decimal(repr(float(price)))).quantize(CENT, ROUND_HALF_EVEN),
            (q * Decimal(repr(float(unit_cost)))).quantize(CENT, ROUND_HALF_EVEN))


def _poisson_ppf(u: np.ndarray, lam: np.ndarray) -> np.ndarray:
    """Inverse CDF per customer column, so quantity draws never shift position."""
    top = int(lam.max() + 12 * np.sqrt(lam.max()) + 20)
    pmf = np.empty((top, lam.size))
    pmf[0] = np.exp(-lam)
    for k in range(1, top):
        pmf[k] = pmf[k - 1] * lam / k
    cdf = np.cumsum(pmf, axis=0)
    return np.stack([np.searchsorted(cdf[:, j], u[:, j]) for j in range(lam.size)], axis=1)


def _mean_one(rng, sigma: float, shape) -> np.ndarray:
    return np.exp(sigma * rng.standard_normal(shape) - sigma ** 2 / 2)


def generate(cfg: Resolved, config_hash: str):
    """Returns (observable tables without dataset_id, private ground truth)."""
    seed = cfg.execution.seed
    n_days = (cfg.calendar.end_date - cfg.calendar.start_date).days + 1
    days = [cfg.calendar.start_date + dt.timedelta(d) for d in range(n_days)]
    prod = population.products(cfg)
    cust = population.customers(cfg, n_days)
    n_p, n_c = len(prod.ids), len(cust.ids)
    category_ids = [f"CAT-{k + 1:03d}" for k in prod.category]
    mult = interventions.multipliers(cfg, days, prod.ids, category_ids)

    occurrence = get_rng(seed, "purchase_occurrence").random((n_days, n_c))
    selection = get_rng(seed, "product_selection").random((n_days, n_c))
    quantity = get_rng(seed, "order_quantity").random((n_days, n_c))
    price_eps = _mean_one(get_rng(seed, "price_variability"),
                          cfg.generative.price_noise_sigma, (n_days, n_p))
    cost_eps = _mean_one(get_rng(seed, "cost_variability"),
                         cfg.generative.cost_noise_sigma, (n_days, n_p))

    p_daily = 1 - (1 - cfg.commercial.weekly_purchase_probability) ** (1 / 7)
    amp = cfg.seasonality.annual_amplitude if cfg.seasonality.enabled else 0.0
    season = 1 + amp * np.sin(2 * np.pi * np.arange(n_days) / 365.25)
    pi = np.clip(np.outer(season * mult["demand_intensity"], p_daily * cust.propensity), 0, 1)
    eligible = np.arange(n_days)[:, None] >= cust.acquisition_day[None, :]
    buys = eligible & (occurrence < pi)
    units = 1 + _poisson_ppf(quantity, cust.order_lambda)

    price = prod.base_price[None, :] * mult["realized_price"] * price_eps
    cost = prod.base_cost[None, :] * mult["unit_cost"] * cost_eps
    pref = cust.preference[:, prod.category]                     # customer x product

    facts = []
    for d in range(n_days):
        buyers = np.flatnonzero(buys[d])
        if not buyers.size:
            continue
        weights = pref[buyers] * (prod.weight * mult["product_mix"][d])
        cdf = np.cumsum(weights, axis=1)
        chosen = (cdf <= (selection[d, buyers] * cdf[:, -1])[:, None]).sum(axis=1)
        for j, i in zip(buyers, np.minimum(chosen, n_p - 1)):
            q = int(units[d, j])
            revenue, cogs = line_amounts(q, price[d, i], cost[d, i])
            facts.append({
                "transaction_id": f"TXN-{len(facts) + 1:09d}",
                "event_date": days[d],
                "product_id": prod.ids[i],
                "customer_id": cust.ids[j],
                "region_id": f"REG-{cust.region[j] + 1:03d}",
                "channel_id": f"CHN-{cust.channel[j] + 1:03d}",
                "units": Decimal(q).quantize(UNIT),
                "net_revenue": revenue,
                "cogs": cogs,
                "currency_code": cfg.commercial.currency_code,
                "uom_code": cfg.commercial.uom_code,
            })

    p = cfg.population
    tables = {
        "fact_transactions": facts,
        "dim_product": [{"product_id": pid, "product_name": f"Product {pid[-4:]}",
                         "category_id": cat, "uom_code": cfg.commercial.uom_code}
                        for pid, cat in zip(prod.ids, category_ids)],
        "dim_customer": [{"customer_id": cid, "customer_segment": f"SEG-{s + 1:02d}",
                          "region_id": f"REG-{r + 1:03d}", "preferred_channel_id": f"CHN-{h + 1:03d}"}
                         for cid, s, r, h in zip(cust.ids, cust.segment, cust.region, cust.channel)],
        "dim_date": [{"event_date": d} for d in days],
        "dim_region": [{"region_id": f"REG-{k:03d}"} for k in range(1, p.regions + 1)],
        "dim_channel": [{"channel_id": f"CHN-{k:03d}"} for k in range(1, p.channels + 1)],
        "dim_category": [{"category_id": f"CAT-{k:03d}"} for k in range(1, p.categories + 1)],
        "dim_dataset": [{"engine_version": __version__, "schema_version": SCHEMA_VERSION}],
    }
    truth = {
        "interventions": interventions.ground_truth(cfg, config_hash, prod.ids, category_ids),
        "expected_phenomena": cfg.scenario.expected_phenomena,
        "latent_customers": [
            {"customer_id": c, "acquisition_date": days[a].isoformat(),
             "propensity": float(f), "order_lambda": float(l), "preference": [float(x) for x in w]}
            for c, a, f, l, w in zip(cust.ids, cust.acquisition_day, cust.propensity,
                                     cust.order_lambda, cust.preference)],
        "latent_products": [
            {"product_id": i, "base_price": float(a), "base_unit_cost": float(b), "weight": float(w)}
            for i, a, b, w in zip(prod.ids, prod.base_price, prod.base_cost, prod.weight)],
    }
    return tables, truth
