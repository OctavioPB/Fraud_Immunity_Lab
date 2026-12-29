// louvain_project.cypher — Project recent account-to-account transfers into GDS.
//
// Creates a named in-memory graph for Louvain community detection.
// Drop it first (louvain_drop.cypher) if it exists.
//
// Merchants are stored as Account nodes named merchant_<id>. They are left out:
// otherwise all customers of one shop would look like one community.
// Returns a null graphName when no transfer matches.
//
// Parameters:
//   $graph_name     string  name for the in-memory GDS graph (e.g. "fraud-ring-graph")
//   $since_ms       int     epoch ms — only include edges newer than this (rolling window)

MATCH (sender:Account)-[sent:SENT_TO]->(receiver:Account)
WHERE sent.timestamp >= $since_ms
  AND sender.tenant_id = receiver.tenant_id
  AND NOT receiver.account_id STARTS WITH 'merchant_'
WITH gds.graph.project($graph_name, sender, receiver) AS graph
RETURN graph.graphName         AS graphName,
       graph.nodeCount         AS nodeCount,
       graph.relationshipCount AS relationshipCount
