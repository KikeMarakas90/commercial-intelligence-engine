CREATE SCHEMA IF NOT EXISTS canonical;
CREATE SCHEMA IF NOT EXISTS metadata;
CREATE SCHEMA IF NOT EXISTS published;

CREATE TABLE canonical.fact_transactions (
    dataset_id VARCHAR NOT NULL,
    transaction_id VARCHAR NOT NULL,
    event_date DATE NOT NULL,
    product_id VARCHAR NOT NULL,
    customer_id VARCHAR NOT NULL,
    region_id VARCHAR NOT NULL,
    channel_id VARCHAR NOT NULL,
    units DECIMAL(18,4) NOT NULL,
    net_revenue DECIMAL(20,2) NOT NULL,
    cogs DECIMAL(20,2) NOT NULL,
    currency_code VARCHAR NOT NULL,
    uom_code VARCHAR NOT NULL,
    PRIMARY KEY (dataset_id, transaction_id),
    CHECK (units > 0),
    CHECK (net_revenue > 0),
    CHECK (cogs >= 0)
);
