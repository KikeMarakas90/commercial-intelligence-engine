"""Canonical contracts CT-001..CT-008: column order, logical type, primary key."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Table:
    columns: tuple[tuple[str, str], ...]   # (name, str | date | dec4 | dec2)
    key: tuple[str, ...]                   # primary key, excluding dataset_id

    @property
    def names(self):
        return tuple(n for n, _ in self.columns)


def _t(spec: str, *key: str) -> Table:
    return Table(tuple(tuple(c.split(":")) for c in spec.split()), key)


TABLES: dict[str, Table] = {
    "fact_transactions": _t(
        "dataset_id:str transaction_id:str event_date:date product_id:str customer_id:str "
        "region_id:str channel_id:str units:dec4 net_revenue:dec2 cogs:dec2 "
        "currency_code:str uom_code:str", "transaction_id"),
    "dim_product": _t(
        "dataset_id:str product_id:str product_name:str category_id:str uom_code:str", "product_id"),
    "dim_customer": _t(
        "dataset_id:str customer_id:str customer_segment:str region_id:str "
        "preferred_channel_id:str", "customer_id"),
    "dim_date": _t("dataset_id:str event_date:date", "event_date"),
    "dim_region": _t("dataset_id:str region_id:str", "region_id"),
    "dim_channel": _t("dataset_id:str channel_id:str", "channel_id"),
    "dim_category": _t("dataset_id:str category_id:str", "category_id"),
    "dim_dataset": _t("dataset_id:str engine_version:str schema_version:str", "engine_version"),
}
SCHEMA_VERSION = "0.1.0"
