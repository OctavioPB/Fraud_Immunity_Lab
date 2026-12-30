# Safety and compliance

> Technical reference for [Fraud Immunity Lab](../README.md).

## Safety and Compliance

This system generates synthetic fraud data. Several safeguards are mandatory and non-negotiable:

- **Kill-switch**: `RED_TEAM_ENABLED=false` stops all attacker agent DAGs immediately. Default is `false` in production.
- **Dry-run mode**: `SYNTHETIC_INJECTION_DRY_RUN=true` generates scenarios without publishing to Kafka. Default is `true` in staging.
- **Immutable tagging**: every synthetic record carries `{"synthetic": true, "origin": "red_team"}`. These tags cannot be stripped.
- **PII boundary**: account IDs are tokenized before embedding. Raw names, SSNs, or card numbers never enter Pinecone or Neo4j. Tokens depend on the private `PII_TOKEN_SECRET`; without it, tokenization refuses to run. The event consumers log event IDs, never account IDs.
- **Audit trail**: all generated scenarios are written to the append-only `synthetic_audit` Kafka topic before injection.
- **Detection gate**: a new attack scenario type cannot be deployed to production unless the detection layer demonstrates ≥90% recall in staging first.

See [planning/CLAUDE.md](../planning/CLAUDE.md) for the full seven hard rules and [infra/RUNBOOK.md](../infra/RUNBOOK.md) for operational procedures.
