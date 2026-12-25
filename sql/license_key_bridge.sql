-- License Key Preservation Bridge
--
-- Keeps every Lemon Squeezy license key string, its status and its activation count
-- after you move billing to Paddle, Dodo Payments, Creem or Stripe, so existing
-- customers never have to re-enter or replace a key.
--
-- Why: Lemon Squeezy stops processing payments on 2027-03-31. Stripe Managed Payments
-- does not include license keys or file delivery, and Paddle lists license keys as
-- "yours to rebuild". Your app therefore needs its own record of keys already issued.
--
-- Portable SQL: runs on PostgreSQL 12+ and SQLite 3.24+.
-- Load the exported keys with:  python3 sql/import_license_keys.py --db bridge.sqlite --license-keys examples/license_keys.csv

CREATE TABLE IF NOT EXISTS license_key_bridge (
    license_key          TEXT PRIMARY KEY,          -- exact Lemon Squeezy key string, never rewritten
    ls_license_key_id    TEXT,
    ls_store_id          TEXT,
    ls_customer_id       TEXT,
    ls_order_id          TEXT,
    ls_order_item_id     TEXT,
    ls_product_id        TEXT,
    customer_email       TEXT,
    customer_name        TEXT,
    status               TEXT NOT NULL DEFAULT 'inactive'
                         CHECK (status IN ('inactive', 'active', 'expired', 'disabled')),
    disabled             INTEGER NOT NULL DEFAULT 0 CHECK (disabled IN (0, 1)),
    activation_limit     INTEGER,                   -- NULL or 0 = unlimited (Lemon Squeezy semantics)
    instances_count      INTEGER NOT NULL DEFAULT 0, -- activations carried over from Lemon Squeezy
    expires_at           TEXT,                      -- ISO 8601, NULL = perpetual
    source               TEXT NOT NULL DEFAULT 'lemon_squeezy',
    new_provider         TEXT,                      -- paddle | dodo | creem | stripe | self
    new_provider_ref     TEXT,                      -- customer/subscription/license id in the new provider
    ls_created_at        TEXT,
    imported_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_license_key_bridge_email ON license_key_bridge (customer_email);
CREATE INDEX IF NOT EXISTS idx_license_key_bridge_status ON license_key_bridge (status);
CREATE INDEX IF NOT EXISTS idx_license_key_bridge_ls_id ON license_key_bridge (ls_license_key_id);

-- One row per device/installation that activated a key (Lemon Squeezy "license key instances").
CREATE TABLE IF NOT EXISTS license_key_bridge_instances (
    instance_id          TEXT PRIMARY KEY,          -- Lemon Squeezy instance id, or a new UUID
    license_key          TEXT NOT NULL REFERENCES license_key_bridge (license_key),
    instance_name        TEXT,
    activated_at         TEXT,
    deactivated_at       TEXT,
    source               TEXT NOT NULL DEFAULT 'lemon_squeezy'
);

CREATE INDEX IF NOT EXISTS idx_license_key_bridge_instances_key ON license_key_bridge_instances (license_key);

-- Maps Lemon Squeezy product/variant ids to the new provider's product/price ids.
CREATE TABLE IF NOT EXISTS product_id_map (
    ls_product_id        TEXT NOT NULL,
    ls_variant_id        TEXT NOT NULL DEFAULT '',
    new_provider         TEXT NOT NULL,
    new_product_id       TEXT,
    new_price_id         TEXT,
    PRIMARY KEY (ls_product_id, ls_variant_id, new_provider)
);

-- Keys that are valid right now: not disabled, not expired.
DROP VIEW IF EXISTS license_key_bridge_valid;
CREATE VIEW license_key_bridge_valid AS
SELECT license_key,
       customer_email,
       status,
       activation_limit,
       instances_count,
       expires_at
FROM license_key_bridge
WHERE disabled = 0
  AND status NOT IN ('disabled', 'expired')
  AND (expires_at IS NULL OR expires_at > CURRENT_TIMESTAMP);

-- Dual-check validation pattern (application side):
--   1. Look the key up in license_key_bridge_valid.
--   2. If found, apply the same activation_limit rules Lemon Squeezy applied
--      (NULL or 0 = unlimited; otherwise instances_count must stay <= activation_limit).
--   3. If not found, and the shutdown has not happened yet, fall back to the
--      Lemon Squeezy License API, then store the result here.
--   4. After 2027-03-31 only step 1-2 remain.
--
-- Example lookup:
--   SELECT * FROM license_key_bridge_valid WHERE license_key = ?;
