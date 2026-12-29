// cluster_signals.cypher — Compute risk signals for a candidate fraud ring cluster.
//
// Given a list of account_ids in the same Louvain community, returns:
//   - total_flow: sum of SENT_TO amounts within the cluster
//   - unidirectional_ratio: fraction of edges that flow only one way (laundering signal)
//   - shared_ip_count: distinct IPs shared by >= 2 accounts (collusion signal)
//   - shared_device_count: distinct devices shared by >= 2 accounts (collusion signal)
//   - synthetic_edge_count: number of SENT_TO edges tagged synthetic=true
//
// Parameters:
//   $account_ids    list<string>  tokenized account_ids in the candidate cluster
//   $since_ms       int           epoch ms — only edges newer than this
//   $tenant_id      string        tenant that owns the accounts

MATCH (a:Account)-[s:SENT_TO]->(b:Account)
WHERE a.account_id IN $account_ids
  AND a.tenant_id = $tenant_id
  AND b.account_id IN $account_ids
  AND b.tenant_id = $tenant_id
  AND s.timestamp >= $since_ms
WITH s, EXISTS { MATCH (b)-[:SENT_TO]->(a) } AS has_reverse
WITH
  sum(s.amount) AS total_flow,
  count(s) AS edge_count,
  sum(CASE WHEN s.synthetic = true THEN 1 ELSE 0 END) AS synthetic_edge_count,
  sum(CASE WHEN has_reverse THEN 0 ELSE 1 END) AS one_way_edges

// Subqueries always return one row, so a ring without logins or devices keeps
// its other signals. DISTINCT: repeat logins by one account are not sharing.
CALL {
  MATCH (ip:IPAddress)<-[:LOGGED_IN_FROM]-(acc:Account)
  WHERE acc.account_id IN $account_ids
    AND acc.tenant_id = $tenant_id
  WITH ip, count(DISTINCT acc) AS accounts_per_ip
  WHERE accounts_per_ip >= 2
  RETURN count(ip) AS shared_ip_count
}
CALL {
  MATCH (d:Device)<-[:USED_DEVICE]-(acc:Account)
  WHERE acc.account_id IN $account_ids
    AND acc.tenant_id = $tenant_id
  WITH d, count(DISTINCT acc) AS accounts_per_device
  WHERE accounts_per_device >= 2
  RETURN count(d) AS shared_device_count
}

RETURN
  total_flow,
  edge_count,
  CASE WHEN edge_count > 0
       THEN toFloat(one_way_edges) / edge_count
       ELSE 0.0
  END AS unidirectional_ratio,
  shared_ip_count,
  shared_device_count,
  synthetic_edge_count
