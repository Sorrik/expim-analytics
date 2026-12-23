PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY, sku TEXT NOT NULL UNIQUE, name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS marketplaces (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS listings (
    id INTEGER PRIMARY KEY, marketplace_id INTEGER NOT NULL REFERENCES marketplaces(id),
    product_id INTEGER NOT NULL REFERENCES products(id), external_sku TEXT NOT NULL,
    UNIQUE(marketplace_id, external_sku)
);
CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id),
    day TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity > 0),
    unit_cost INTEGER NOT NULL CHECK(unit_cost >= 0)
);
CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY, listing_id INTEGER NOT NULL REFERENCES listings(id),
    day TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity > 0),
    unit_price INTEGER NOT NULL CHECK(unit_price >= 0)
);
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY, sale_id INTEGER NOT NULL REFERENCES sales(id),
    kind TEXT NOT NULL CHECK(kind IN ('commission','logistics','advertising')),
    amount INTEGER NOT NULL CHECK(amount >= 0), UNIQUE(sale_id, kind)
);
-- Derived data, rebuilt transactionally whenever the source ledger changes.
CREATE TABLE IF NOT EXISTS fifo_allocations (
    sale_id INTEGER NOT NULL REFERENCES sales(id),
    receipt_id INTEGER NOT NULL REFERENCES receipts(id),
    quantity INTEGER NOT NULL CHECK(quantity > 0),
    PRIMARY KEY(sale_id, receipt_id)
);
CREATE INDEX IF NOT EXISTS receipts_product_day ON receipts(product_id, day, id);
CREATE INDEX IF NOT EXISTS sales_day ON sales(day, id);
CREATE INDEX IF NOT EXISTS sales_listing ON sales(listing_id);
CREATE INDEX IF NOT EXISTS fifo_receipt ON fifo_allocations(receipt_id);
