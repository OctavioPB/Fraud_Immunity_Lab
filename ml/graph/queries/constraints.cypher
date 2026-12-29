// constraints.cypher — Schema constraints and indexes
// Applied by infra/seed.sh. Safe to run again on a new or existing database.
// CLAUDE.md: Node labels PascalCase, relationship types SCREAMING_SNAKE_CASE.

// IDs are unique within a tenant, not globally: two tenants may share a merchant,
// device or account ID. IP addresses are deliberately shared between tenants.
CREATE CONSTRAINT account_per_tenant_unique IF NOT EXISTS
FOR (a:Account) REQUIRE (a.tenant_id, a.account_id) IS UNIQUE;

CREATE CONSTRAINT transaction_per_tenant_unique IF NOT EXISTS
FOR (t:Transaction) REQUIRE (t.tenant_id, t.transaction_id) IS UNIQUE;

CREATE CONSTRAINT device_per_tenant_unique IF NOT EXISTS
FOR (d:Device) REQUIRE (d.tenant_id, d.device_id) IS UNIQUE;

CREATE CONSTRAINT merchant_per_tenant_unique IF NOT EXISTS
FOR (m:Merchant) REQUIRE (m.tenant_id, m.merchant_id) IS UNIQUE;

CREATE CONSTRAINT fraud_ring_per_tenant_unique IF NOT EXISTS
FOR (fr:FraudRing) REQUIRE (fr.tenant_id, fr.ring_id) IS UNIQUE;

CREATE CONSTRAINT ip_address_unique IF NOT EXISTS
FOR (ip:IPAddress) REQUIRE ip.address IS UNIQUE;

// Remove the earlier global constraints from existing databases. This runs after
// the new ones are in place, so uniqueness is never left unchecked.
DROP CONSTRAINT account_id_unique IF EXISTS;
DROP CONSTRAINT account_account_id_unique IF EXISTS;
DROP CONSTRAINT transaction_id_unique IF EXISTS;
DROP CONSTRAINT transaction_transaction_id_unique IF EXISTS;
DROP CONSTRAINT device_id_unique IF EXISTS;
DROP CONSTRAINT device_device_id_unique IF EXISTS;
DROP CONSTRAINT merchant_id_unique IF EXISTS;
DROP CONSTRAINT merchant_merchant_id_unique IF EXISTS;
DROP CONSTRAINT fraud_ring_id_unique IF EXISTS;
DROP CONSTRAINT fraudring_ring_id_unique IF EXISTS;

// Indexes for lookup-heavy query paths
CREATE INDEX account_segment_idx IF NOT EXISTS
FOR (a:Account) ON (a.segment);

CREATE INDEX transaction_timestamp_idx IF NOT EXISTS
FOR (t:Transaction) ON (t.timestamp);

CREATE INDEX transaction_synthetic_idx IF NOT EXISTS
FOR (t:Transaction) ON (t.synthetic);

CREATE INDEX fraud_ring_risk_score_idx IF NOT EXISTS
FOR (fr:FraudRing) ON (fr.risk_score);

CREATE INDEX account_label_idx IF NOT EXISTS
FOR (a:Account) ON (a.label);

CREATE INDEX account_tenant_id_idx IF NOT EXISTS
FOR (a:Account) ON (a.tenant_id);
