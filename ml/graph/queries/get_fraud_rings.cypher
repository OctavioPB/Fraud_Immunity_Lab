// get_fraud_rings.cypher — Retrieve one tenant's most recent fraud rings.
//
// Parameters:
//   $tenant_id        string  only rings owned by this tenant
//   $min_risk_score   float   minimum risk_score to include (e.g. 0.70)
//   $since_ms         int     only rings detected after this epoch ms
//   $limit            int     max rings to return

MATCH (ring:FraudRing {tenant_id: $tenant_id})
// detected_at_ms: name used by demo rings seeded before 2026-12-29
WITH ring, coalesce(ring.detected_at, ring.detected_at_ms, 0) AS detected_at
WHERE ring.risk_score >= $min_risk_score
  AND detected_at >= $since_ms
OPTIONAL MATCH (ring)-[:INCLUDES]->(member:Account)
WITH ring, detected_at, collect(member.account_id) AS member_ids
RETURN
  ring.ring_id       AS ring_id,
  ring.community_id  AS community_id,
  ring.risk_score    AS risk_score,
  ring.signals       AS signals,
  ring.total_flow    AS total_flow,
  ring.member_count  AS member_count,
  ring.synthetic     AS synthetic,
  detected_at,
  member_ids
ORDER BY detected_at DESC, risk_score DESC
LIMIT $limit
