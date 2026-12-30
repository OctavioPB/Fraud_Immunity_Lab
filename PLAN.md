# PLAN.md — Sprint Roadmap
## Sovereign Fraud Immunity Lab (`inmunidad-sintetica`)

> **Source of truth for delivery.** Update task status inline (`[ ]` → `[x]`).
> All UI/design deliverables reference `BRAND.md`. All architectural decisions reference `CLAUDE.md`.

---

## Timeline at a Glance

| Sprint | Name | Weeks | Goal |
|---|---|---|---|
| 1 | Foundation & Infrastructure | 1–2 | Repo, local stack, CI/CD skeleton |
| 2 | Kafka Ingestion Pipeline | 3–4 | Real-time event streams flowing |
| 3 | Attacker Agent Framework | 5–6 | LLM agents generating valid scenarios |
| 4 | Red-Team Orchestration (Airflow) | 7–8 | End-to-end DAG: generate → inject → audit |
| 5 | Vector Intelligence (Pinecone) | 9–10 | Behavioral profiles + drift detection live |
| 6 | Graph Intelligence (Neo4j) | 11–12 | Fraud ring detection operational |
| 7 | Immunity Score Engine | 13–14 | Composite metric computed + API exposed |
| 8 | Dashboard (Next.js) | 15–16 | CMO-facing Immunity Score dashboard |
| 9 | Hardening & Multi-Tenancy | 17–18 | Auth, rate limits, cost controls, perf |
| 10 | Beta Launch | 19–20 | 5 paying customers onboarded |
| 11 | Repair the Foundation | TBD | Events flow end to end; CI can be trusted |
| 12 | Close the Measurement Loop | TBD | Real attack results drive the score |
| 13 | Make the Number Defensible | TBD | Intervals, MITRE F3 coverage, evidence report |
| 14 | Test the Customer's Detector | TBD | First pilot on an external detector |
| 15 | Realistic Scenarios and Money at Risk | TBD | Money flows, payment scams, expected loss |
| 16 | Adaptive Testing and Guidance | TBD | Self-directed tests with verified fixes |

---

## Sprint 1 — Foundation & Infrastructure
**Weeks 1–2 | Goal: Every engineer can clone, run, and contribute from day one**

### Infrastructure
- [x] Initialize Git repository with branch protection on `main`; require PR reviews
- [x] Create `CLAUDE.md`, `PLAN.md`, `BRAND.md` (stub) in root
- [x] Scaffold directory structure per `CLAUDE.md §2`
- [x] Add `.env.example` with all variables documented in `CLAUDE.md §5`
- [x] Add `.gitignore` (Python, Node, `.env`, `__pycache__`, `.next`)

### Local Dev Stack (Docker Compose)
- [x] `docker-compose.yml` with services: Kafka + Zookeeper, Airflow (webserver + scheduler + worker), Pinecone local emulator (or mock), Neo4j, Redis, FastAPI, Next.js
- [x] Health checks on all services; `make up` / `make down` convenience targets
- [x] Seed script: creates Kafka topics, Pinecone indexes, Neo4j constraints on startup

### CI/CD
- [x] GitHub Actions pipeline: lint (Ruff + ESLint), format check (Black + Prettier), unit tests
- [x] Pre-commit hooks: Black, Ruff, `detect-secrets` (blocks `.env` commits)
- [x] `Makefile` targets: `test`, `lint`, `format`, `up`, `down`, `seed`

### Definition of Done
- `make up && make seed` produces a fully operational local stack with no manual steps
- CI passes on an empty `main` branch
- All seven hard rules from `CLAUDE.md` are codified as lint rules or pre-commit checks where automatable

---

## Sprint 2 — Kafka Ingestion Pipeline
**Weeks 3–4 | Goal: Real-time transactional, login, and device events flow into consumable streams**

### Kafka Schema Design
- [x] Define Avro schemas for three event types:
  - `TransactionEvent`: `{transaction_id, account_id, amount, currency, merchant_id, timestamp, metadata}`
  - `LoginEvent`: `{session_id, account_id, ip_address, user_agent, geo, timestamp, success}`
  - `DeviceEvent`: `{device_id, account_id, fingerprint, os, app_version, timestamp}`
- [x] Register schemas in Schema Registry; version-lock in `ingestion/schemas/`
- [x] Document all fields with `doc` attributes in Avro schema files

### Kafka Consumers (`ingestion/consumers/`)
- [x] `transaction_consumer.py` — consumes `KAFKA_TOPIC_TRANSACTIONS`; validates schema; emits to internal processing queue
- [x] `login_consumer.py` — consumes `KAFKA_TOPIC_LOGINS`
- [x] `device_consumer.py` — consumes `KAFKA_TOPIC_DEVICES`
- [x] Base consumer class with: auto-offset reset, dead-letter topic on schema failure, structured logging (JSON)
- [x] Consumer group config ensures exactly-once processing semantics

### Synthetic Event Producer (Testing & Red-Team)
- [x] `ingestion/producers/synthetic_producer.py` — generates realistic fake events for load testing and red-team injection
- [x] **Always tags synthetic events**: `{"synthetic": true, "origin": "red_team"}` in event metadata
- [x] Respects `SYNTHETIC_INJECTION_DRY_RUN` env flag — logs instead of publishing when `true`

### Monitoring
- [x] Consumer lag metric exposed via `/metrics` endpoint (Prometheus-compatible)
- [x] Alert threshold config for consumer lag > 1000 messages

### Definition of Done
- 10,000 synthetic events/minute sustained throughput with < 500ms end-to-end latency
- Dead-letter topic captures 100% of malformed events with error metadata
- Consumer lag metric visible in local Prometheus

---

## Sprint 3 — Attacker Agent Framework
**Weeks 5–6 | Goal: LLM-powered agents generate structurally valid, diverse fraud scenarios**

### Base Agent Architecture (`red_team/agents/`)
- [x] `base_agent.py` — abstract class: `generate_scenario() -> ScenarioConfig`; enforces rate limiting, cost tracking, output validation
- [x] `ScenarioConfig` Pydantic model: `{attack_type, complexity, target_segment, evasion_tactics, transaction_pattern, expected_detection_signals}`
- [x] JSON Schema validation on every agent output; invalid outputs are logged and retried (max 3 attempts)
- [x] All agent calls append to `synthetic_audit` Kafka topic immediately (before injection)

### Attacker Agents
- [x] `phishing_agent.py` — generates phishing email + credential stuffing scenarios
  - Inputs: target segment config, sophistication level
  - Outputs: login event sequence + transaction pattern that follows a successful phishing attack
- [x] `laundering_agent.py` — generates money-laundering chain scenarios
  - Outputs: multi-hop transaction graph (structured for Neo4j ingestion) designed to look legitimate
- [x] `account_takeover_agent.py` — generates ATO patterns: device fingerprint changes, login anomalies, rapid payee additions
- [x] Prompt templates stored in `red_team/agents/prompts/` as versioned `.j2` (Jinja2) files — never hardcoded

### Scenario Config Library (`red_team/scenarios/`)
- [x] At least 10 seed scenario YAML configs covering: card fraud, synthetic identity, first-party fraud, mule accounts, smurfing
- [x] YAML schema enforced via `pydantic-settings`

### Safety Controls
- [x] `RED_TEAM_ENABLED` check as a decorator (`@require_red_team_enabled`) applied to all agent entry points
- [x] LLM cost budget cap per DAG run (configurable via Airflow Variable)
- [x] No agent may output raw PII — output validator strips and flags any detected PII patterns

### Definition of Done
- Each agent generates ≥ 20 unique, schema-valid scenarios without repetition in a single run
- Output validator rejects 100% of structurally invalid or PII-containing outputs
- Cost per 100 scenarios < $2.00 (tracked in agent logs)

---

## Sprint 4 — Red-Team Orchestration (Airflow)
**Weeks 7–8 | Goal: Full automated attack cycle — generate, inject, audit — runs on schedule**

### DAG Architecture (`red_team/dags/`)
- [x] `attack_orchestrator.py` — master DAG; tags: `["red_team"]`
  - Tasks: `select_scenario` → `generate_synthetic_fraud` → `validate_output` → `inject_to_kafka` → `log_to_audit` → `trigger_detection_eval`
  - Schedule: configurable (default: every 6 hours in staging, manual-trigger in prod)
  - Respects `RED_TEAM_ENABLED` at DAG level — skips all tasks if `false`
- [x] `scenario_generator.py` — DAG that maintains scenario library freshness; generates new scenario variants weekly
- [x] `model_retraining_trigger.py` — DAG that triggers ML retraining when detection recall drops below threshold

### TaskFlow Implementation
- [x] All tasks use `@task` decorator
- [x] Secrets via Airflow Connections — no env var interpolation in DAG files
- [x] XCom usage minimized; pass only scenario IDs between tasks (full payloads go through Kafka)
- [x] Every DAG has `doc_md` string with: purpose, trigger conditions, dependencies, kill-switch behavior

### Audit Trail
- [x] `log_to_audit` task appends to `synthetic_audit` topic: `{scenario_id, attack_type, generated_at, injected_at, dry_run, agent_version, cost_usd}`
- [x] Audit records include DAG run ID for traceability

### Definition of Done
- End-to-end DAG run completes in < 5 minutes for a batch of 50 scenarios
- Kill-switch test: setting `RED_TEAM_ENABLED=false` stops all tasks within one DAG evaluation cycle
- Audit topic receives exactly one record per scenario, always

---

## Sprint 5 — Vector Intelligence (Pinecone)
**Weeks 9–10 | Goal: Behavioral profiles stored; drift detection flags anomalies in real time**

### Behavioral Profile Builder (`ml/embeddings/`)
- [x] `profile_builder.py` — ingests clean transaction history; generates per-user behavioral embedding
  - Embedding input: transaction amount distribution, merchant category mix, time-of-day patterns, geo patterns (serialized as text + structured fields)
  - Model: `text-embedding-3-large`
  - Upsert to Pinecone with metadata: `{account_id, label, last_updated, transaction_count}`
- [x] `synthetic_profile_injector.py` — takes attacker agent output; embeds synthetic fraud pattern; upserts with `label: synthetic_fraud`
- [x] PII tokenizer middleware: strips/tokenizes account numbers and names before any embedding call

### Drift Detection (`ml/anomaly/`)
- [x] `drift_detector.py`:
  - Query Pinecone for top-k nearest neighbors to incoming transaction embedding
  - Compute weighted cosine similarity score
  - Return `DriftResult(score, flagged, nearest_neighbors, drift_type)`
  - Threshold configurable per account segment (conservative for high-value accounts)
- [x] `anomaly_pipeline.py` — Celery task that runs drift detection on every `TransactionEvent` from Kafka
- [x] Results published to `KAFKA_TOPIC_DETECTION_RESULTS` for downstream consumption

### Index Management
- [x] Two Pinecone indexes: `clean-profiles` + `suspicious-profiles` (per `CLAUDE.md §5`)
- [x] Nightly job: refresh clean profiles for accounts with > 100 new transactions (`profile_refresh_dag.py`)
- [x] Staleness detection: alert if any profile is > 30 days old

### Definition of Done
- Drift detection latency < 200ms p99 on a cold query
- Synthetic fraud profiles (injected by red-team DAG) are correctly classified as `flagged: true` with ≥ 90% recall
- Zero raw PII in any Pinecone vector or metadata field

---

## Sprint 6 — Graph Intelligence (Neo4j)
**Weeks 11–12 | Goal: Fraud ring detection via account relationship graph**

### Graph Schema (`ml/graph/`)
- [x] Node types: `Account`, `Transaction`, `Device`, `Merchant`, `IPAddress`
- [x] Relationships:
  - `(Account)-[:SENT_TO]->(Account)` (with `amount`, `timestamp` properties)
  - `(Account)-[:LOGGED_IN_FROM]->(IPAddress)`
  - `(Account)-[:USED_DEVICE]->(Device)`
  - `(Account)-[:TRANSACTED_AT]->(Merchant)`
- [x] Cypher constraints: `UNIQUE` on `Account.account_id`, `Transaction.transaction_id`
- [x] All Cypher queries parameterized; stored in `ml/graph/queries/` as `.cypher` files

### Graph Ingestion
- [x] `graph_ingestion.py` — Kafka consumer that writes `TransactionEvent` and `LoginEvent` to Neo4j in real time
- [x] Batch loader for historical data backfill (parallelized by account segment)
- [x] Synthetic fraud transactions tagged with `synthetic: true` property on nodes and relationships

### Community Detection (`ml/graph/community_detection.py`)
- [x] Run Louvain algorithm via Neo4j GDS on `SENT_TO` relationship graph
- [x] Flag clusters where:
  - Cluster size > configurable threshold AND
  - Money flow is predominantly unidirectional (laundering signal) AND
  - Accounts share `IPAddress` or `Device` nodes (collusion signal)
- [x] Output: `FraudRing(ring_id, member_account_ids, risk_score, signals[])`
- [x] Results stored back in Neo4j as `FraudRing` nodes linked to member `Account` nodes

### Airflow Integration
- [x] Add `community_detection_dag.py` — runs Louvain daily + on-demand trigger from red-team DAG
- [x] Alert task: if new fraud ring detected with risk_score > 0.85, publish to `KAFKA_TOPIC_ALERTS`

### Definition of Done
- Graph ingestion sustains 5,000 transaction edges/minute
- Louvain detects synthetic laundering rings (injected by `laundering_agent.py`) with ≥ 85% precision
- All Cypher queries return in < 500ms on a 1M-node test graph

---

## Sprint 7 — Immunity Score Engine
**Weeks 13–14 | Goal: Composite Immunity Score computed continuously; exposed via API**

### Score Definition
```
ImmunityScore (0–100) =
  (0.40 × DetectionCoverage)     # % of known synthetic attack types flagged
+ (0.30 × FalsePositiveHealth)   # 1 - false_positive_rate (legitimate txns flagged)
+ (0.20 × ModelFreshness)        # Based on profile age and retraining recency
+ (0.10 × ScenarioDiversity)     # Breadth of attack types tested in last 30 days
```

### Score Engine (`api/routers/immunity_score.py`)
- [x] `ScoreCalculator` service class — pulls inputs from Pinecone stats, Neo4j query, Airflow DAG history
- [x] Score computed per tenant; cached in Redis with 5-minute TTL
- [x] Historical score time series stored in PostgreSQL (new service addition — see infra)
- [x] `GET /immunity-score` — returns current score + component breakdown
- [x] `GET /immunity-score/history?days=30` — returns time series
- [x] `GET /immunity-score/scenarios` — lists attack types tested + detection rate per type

### Scenario Coverage Report
- [x] `ScenarioCoverageReport` — generated daily by Airflow (`scenario_coverage_dag.py`); lists:
  - Tested attack types (last 30 days)
  - Detection recall per type
  - Attack types NOT yet tested (coverage gaps)
  - Recommended scenarios to run next

### FastAPI Foundations
- [x] JWT authentication middleware (algorithm: HS256 per `CLAUDE.md §5`)
- [x] Tenant isolation: all queries scoped by `tenant_id` from JWT claims
- [x] Request/response logging with correlation IDs
- [x] OpenAPI docs auto-generated at `/docs`

### Definition of Done
- Immunity Score updates within 30 seconds of a completed red-team DAG run
- API responds in < 100ms p99 (Redis cache hit path)
- Score components are explainable — every point change has a traceable cause

---

## Sprint 8 — Dashboard (Next.js)
**Weeks 15–16 | Goal: CMO-facing Immunity Score dashboard — functional, designed per BRAND.md**

> ⚠️ All visual decisions (colors, typography, component choices, chart library, animation) are defined in `BRAND.md`. This sprint implements those decisions. Do not design here.

### Core Dashboard Views
- [ ] **Immunity Score Hero** — large score display, trend sparkline, last-updated timestamp
- [ ] **Component Breakdown** — four sub-scores (Detection Coverage, FP Health, Freshness, Diversity) with drill-down
- [ ] **Attack Scenario Map** — table of all tested attack types; detection rate per type; highlight untested gaps
- [ ] **Fraud Ring Visualizer** — graph visualization of detected fraud rings (integrate with Neo4j query via API)
- [ ] **Alert Feed** — real-time feed of high-risk detections (WebSocket from FastAPI)
- [ ] **Red-Team Status** — current DAG run status, last run time, scenarios generated this week

### Technical Implementation
- [ ] Next.js 14 App Router; all data fetching via React Server Components where possible
- [ ] `lib/api.ts` — typed API client (auto-generated from OpenAPI spec)
- [ ] WebSocket hook for real-time alert feed
- [ ] Authentication: JWT stored in httpOnly cookie; middleware protects all dashboard routes
- [ ] Multi-tenant: tenant switcher in nav (for admin users); all API calls scoped to active tenant
- [ ] Chart/visualization library: per `BRAND.md`
- [ ] Accessibility: WCAG 2.1 AA compliance

### Definition of Done
- Lighthouse score ≥ 90 (Performance, Accessibility, Best Practices)
- Dashboard reflects Immunity Score changes within 60 seconds of a DAG run completing
- Fraud Ring Visualizer renders a 500-node ring without jank
- All views defined in `BRAND.md` are implemented with zero visual deviations

---

## Sprint 9 — Hardening & Multi-Tenancy
**Weeks 17–18 | Goal: Production-safe, multi-tenant, cost-controlled, observable**

### Multi-Tenancy
- [ ] All Pinecone vectors namespaced by `tenant_id`
- [ ] All Neo4j queries filtered by `tenant_id` property on all nodes
- [ ] Kafka consumer groups isolated per tenant in managed deployments
- [ ] Tenant provisioning API: `POST /tenants` creates indexes, graph constraints, Airflow Variables

### Security Hardening
- [ ] Rotate all secrets via env; document rotation procedure in `infra/RUNBOOK.md`
- [ ] API rate limiting: per-tenant, per-endpoint (FastAPI middleware + Redis)
- [ ] Input sanitization: all user-supplied strings validated before Cypher or Pinecone metadata insertion
- [ ] Penetration test checklist: SQL injection, Cypher injection, prompt injection into agent prompts
- [ ] Dependency audit: `pip-audit` + `npm audit` in CI

### Cost Controls
- [ ] OpenAI API cost tracker: per-tenant spend logged to PostgreSQL; alert at 80% of monthly budget
- [ ] Pinecone query cache: Redis layer reduces redundant vector queries
- [ ] Airflow DAG cost estimation task runs before agent invocations; aborts if projected cost > budget cap

### Observability
- [ ] Structured JSON logging across all services (correlation ID threaded through)
- [ ] Prometheus metrics: detection latency, score computation time, Kafka lag, LLM cost per run
- [ ] Grafana dashboard (infra-level, not product dashboard): system health at a glance
- [ ] Distributed tracing: OpenTelemetry spans for Kafka → detection → score update path

### Performance
- [ ] Load test: 1,000 concurrent transactions/second with detection latency < 200ms p99
- [ ] Pinecone index optimization: tune `pods` and `replicas` for target throughput
- [ ] Neo4j GDS memory config tuned for Louvain on 10M+ node graphs

### Definition of Done
- Two tenants running simultaneously with zero data bleed between them (verified by integration test)
- Load test passes at 1,000 TPS
- Monthly cost per tenant is projected and within acceptable margin at target volume

---

## Sprint 10 — Beta Launch
**Weeks 19–20 | Goal: 5 paying customers onboarded; system stable under real load**

### Onboarding
- [ ] Tenant provisioning runbook: end-to-end steps for customer success team
- [ ] Historical data backfill pipeline: ingest customer's 90-day transaction history on onboarding
- [ ] Onboarding Airflow DAG: backfill → profile build → baseline score → first red-team run → dashboard access
- [ ] Customer-facing documentation: what is the Immunity Score, how to read the dashboard, what triggers an alert

### Beta Customer Operations
- [ ] Dedicated Slack channel per beta customer (internal) for issue triage
- [ ] Weekly Immunity Score report: auto-generated PDF/email summary per tenant
- [ ] Feedback collection: in-dashboard NPS widget + structured interview guide for CSM calls
- [ ] SLA definition: 99.5% API uptime, < 30-second score refresh, < 5-minute alert delivery

### Launch Readiness Checklist
- [ ] All seven hard rules from `CLAUDE.md` verified in production config
- [ ] `RED_TEAM_ENABLED=false` confirmed default in production Terraform/Helm values
- [ ] `SYNTHETIC_INJECTION_DRY_RUN=true` confirmed default in production
- [ ] Audit trail verified: `synthetic_audit` topic is append-only, retention = forever
- [ ] GDPR/compliance review: PII tokenization verified end-to-end by data protection officer
- [ ] Incident response playbook written and tested (tabletop exercise)
- [ ] Rollback plan for each service documented in `infra/RUNBOOK.md`

### Success Metrics (Beta)
| Metric | Target |
|---|---|
| Paying customers onboarded | ≥ 5 |
| Immunity Score baseline established | All 5 tenants |
| Synthetic attack types in library | ≥ 15 |
| Detection recall on synthetic fraud | ≥ 90% |
| False positive rate on legitimate txns | ≤ 2% |
| Customer NPS (end of sprint) | ≥ 40 |
| P1 incidents | 0 |

### Definition of Done
- 5 customers have an active Immunity Score visible in their dashboard
- First red-team DAG run completed for each customer
- No P1 or P2 incidents in final 5 days of sprint
- Beta retrospective completed; Sprint 11 backlog seeded with customer feedback

---

# Phase 2 — Trustworthy Measurement (Sprints 11–16)

> Fixes the defects found in the December 2026 review and delivers the proposals in [`docs/RESEARCH.md`](docs/RESEARCH.md) (cited as R1–R14).
> Sprints are ordered by dependency and have no dates yet. A sprint starts only when the previous **gate** is met.

**Goal:** the Immunity Score reflects real test results, states its own uncertainty, and can be measured on a customer's detector.

### Defects this phase fixes

"Reproduced" means confirmed by running code. "Read" means found by reading it.

| ID | Defect | Evidence | Sprint |
|---|---|---|---|
| D1 | Consumers reject every Avro event: `timestamp` decodes to `datetime`, the models require `int` | Reproduced | 11 |
| D2 | `TransactionConsumer._emit_for_processing()` is a placeholder, so live transactions are never analyzed | Read | 11, 14 |
| D3 | No service starts the Kafka consumers or a Celery worker | Read | 11 |
| D4 | Nothing creates the `immunity_score_history` table | Read | 11 |
| D5 | A budget of $0 is treated as "not set" and becomes $5 | Reproduced | 11 |
| D6 | 17 unit tests fail; some tests call OpenAI and Redis for real | Reproduced | 11 |
| D7 | CI cannot pass: the kill-switch check fails on 7 files and `.secrets.baseline` is missing | First part reproduced | 11 |
| D8 | Attack results never reach the score (`record_scenario_run()` has no callers) | Read | 12 |
| D9 | The evaluation tests invented accounts, not the injected events | Read | 12 |
| D10 | The attack type leaks into embedded text, and the reference profiles resemble the test events | Read | 12 |
| D11 | The injector loses the payment channel, because the event is rebuilt before publishing | Read | 12 |
| D12 | A non-synthetic fraud ring scores at most 0.80, below the 0.85 alert threshold | Reproduced | 12 |
| D13 | Ring detection always fails: Neo4j rejects the graph projection (`louvain_project.cypher`). Ring signals also look empty without login or device data | First part reproduced | 12 |
| D14 | Retraining decisions use random numbers | Read | 12 |
| D15 | An untested tenant scores 48.5 | Reproduced | 12 |
| D16 | The red-team run and drift detection ignore the tenant | Read | 12 |
| D17 | Injected transfers have no receiving account, so laundering chains never form | Read | 15 |
| D18 | The fraud-rings API always shows sample data: it calls `run_query()` without a driver, and the error is hidden by the fallback. It also reads `detected_at_ms`, while detection stores `detected_at` | First part reproduced | 12 |

### Decisions needed from the product owner

| # | Decision | Recommendation | Needed by |
|---|---|---|---|
| Q1 | Should Hard Rule 6 (90% recall) use the lower confidence bound? | Yes. It is stricter: a type needs 29 tests with no misses, or 46 with one | Sprint 13 |
| Q2 | Adopt the revised score formula? | Yes, as version 2, shown beside version 1 for one release | Sprint 13 |
| Q3 | Are amounts in cents or in whole currency units? The Avro schema says cents; the injector uses dollars | **Decided: whole units** | Sprint 11 |
| Q4 | Allow adaptive scenarios (R7)? | Only on authorized, non-production targets, after a safety review | Sprint 16 |

---

## Sprint 11 — Repair the Foundation
**Goal: events flow from Kafka to storage, and CI can be trusted**

### Event flow
- [x] **D1** Normalize `datetime` to epoch milliseconds in `ingestion/schemas/models.py` for all three events. Add a round-trip test: build → serialize → deserialize → validate
- [x] **D3** Add entry points and `docker-compose.yml` services for the consumers, graph ingestion and the Celery worker. *All started on 2026-12-29; the consumers read every event. The worker needed a Kombu version pin*
- [x] **D2** Connect the transaction consumer to the detection pipeline behind `LIVE_DETECTION_ENABLED`, **default `false`**. Today each transaction would trigger a paid OpenAI call; the flag stays off until Sprint 14 provides a local detector
- [x] Decide Q3 and align the schema text, injector and dashboard

### Data and safety
- [x] **D4** Add versioned database migrations covering every table. Use one connection variable (`DATABASE_URL` and `POSTGRESQL_CONNECTION` are both in use)
- [x] **D5** Replace `budget_usd or default` with an explicit `None` check. Look for the same pattern elsewhere (`amount or …` in the producer)
- [x] Raise budget errors immediately; do not retry them

### Tests and CI
- [x] **D6** Fix the 17 failures by cause:

| Tests | Cause | Fix |
|---|---|---|
| 5 consumer | Defect D1 | Fix the code |
| 1 agent budget | Defect D5 | Fix the code |
| 4 drift detector | Mocks are older than the cached-profile design | Update the tests |
| 2 score API | `mock.patch` does not replace a FastAPI dependency | Use `app.dependency_overrides` in **all** API tests; some pass today without testing anything |
| 3 JWT | PyJWT is in `requirements.txt` but missing from the local environment | Reinstall requirements |
| 1 score calculator | The helper replaces an empty set with the full list | Fix the helper |
| 1 injector tag | Checks the caller; the tag is added inside the producer | Check the published event |

- [x] Block network access in unit tests, so that no test can reach OpenAI, Redis or Kafka
- [x] **D7** Limit the kill-switch check to DAGs that generate or inject synthetic data. Add the missing check to `profile_refresh_dag.py`, which injects synthetic profiles. Create `.secrets.baseline`
- [ ] Add a CI job with real Kafka, Redis, PostgreSQL and Neo4j for integration tests. *Its steps pass locally; the job itself has not run on GitHub*
- [x] Limit the synthetic-tag check to files that write data, and reject data marked `synthetic: False`. This exposed the onboarding DAG, which labelled its generated history as live; now fixed
- [x] Repair the ESLint configuration, which crashed before checking anything
- [x] Make the Neo4j uniqueness constraints per tenant, and look up nodes by tenant and ID together. `make seed` also upgrades existing databases
- [x] Raise unit test coverage from 50% to the 80% that CI requires. Unit tests run whole DAGs with a small stand-in for Airflow (`tests/unit/fakes.py`)
- [x] Restrict `/tenants` to administrators. The `admin` login gets the `tenants:admin` scope; any other token gets 403
- [ ] Add customer accounts tied to one tenant. `admin` is the only login, and the tenant is chosen freely at sign-in, so customers cannot safely be given access
- [ ] Take the tenant for `POST /feedback/nps` from the login. It accepts any `tenant_id`
- [x] Format the repo with Black and Prettier, and apply the automatic Ruff fixes
- [x] Fix the 261 remaining Ruff findings by hand. `random` is allowed only in seven named files that make up demo, stub or synthetic data (see `pyproject.toml`)
- [x] Make `RED_TEAM_ENABLED` and `SYNTHETIC_INJECTION_DRY_RUN` fail safe when Airflow cannot be read, and make the attack DAG use the Airflow dry-run setting
- [x] Give the Airflow containers their own image (`infra/Dockerfile.airflow`) with the project code, dependencies and service settings, and repair the scheduler health check. The attack DAG ran end to end, dry and live, with a stand-in for OpenAI
- [x] Send the attacker agents' own audit records before the Airflow task ends, including failed attempts, and label them with the Airflow dry-run setting. Records that cannot be sent are logged as errors
- [x] Stop paid calls in dry runs: agents return a marked placeholder scenario, embeddings and the detection check are skipped, and placeholders are never sent live or saved to the scenario library
- [x] Fail the injection task when Kafka does not accept the events. A partly sent scenario is audited and not retried
- [x] Record `pii_detected` correctly in both audit records. Scenario IDs are no longer mistaken for account numbers and redacted (2.7% were), and PII written as a number is redacted instead of raising an error

### Gate
- All unit tests pass with no network access, and CI is green
- An integration test publishes one event of each type and finds it stored, with nothing in the dead-letter topic
- A budget of $0 blocks every AI call

**Status (2026-12-29): gate not met.** Unit tests pass with no network, the $0 budget rule is tested, and the integration tests pass repeatedly on real services. Ruff is clean. CI still fails on coverage.

---

## Sprint 12 — Close the Measurement Loop (R1)
**Goal: a missed attack lowers the score and a caught one raises it**

### Results
- [x] New tables: `scenario_runs` (tenant, scenario, detector, totals) and `scenario_outcomes` (transaction, decision, latency)
- [x] **D8** Record *caught*, *missed* or *no answer* for each injected transaction and update the score. "No answer" counts as missed, unless the detector never answered: then the run is stored but not scored. The workflow does this directly for the built-in detector
- [ ] Add a `detection_results` consumer that joins decisions to injected events, for detectors that answer later. Show "no answer" in the dashboard
- [x] Call `record_scenario_run()` with 30-day results. PostgreSQL is the source of truth; Redis is only a cache
- [x] **D9** Evaluate the events that were injected, with the attack type from the scenario file
- [x] **D9** Give attacked accounts a simulated normal history, so that drift can be measured, and measure false alarms on simulated ordinary payments
- [ ] Check with real embeddings that the drift detector lets ordinary payments pass. It compares the text of one payment with the text of a whole profile, so the 0.85 threshold may flag almost everything. The script is ready (`python -m ml.anomaly.check_threshold --pay`, under one cent); it still has to be run with an OpenAI key
- [x] **D16** Pass `tenant_id` through the orchestrator, detection and results
- [ ] **D16** Give every tenant the reference fraud profiles (only `default` has them), and pass the tenant to the graph queries
- [ ] Measure false alarms on real, reviewed traffic, and use that rate in place of the simulated one

### Honest tests
- [ ] **D10** Remove attack types from any text or feature the detector sees. Keep reference profiles separate from test scenarios
- [x] **D11** Publish the event that was built, including its channel
- [x] Add a leak test: changing only the synthetic tag or attack type must not change the detector's decision. The tag stays on every record (Hard Rule 3)

### Graph
- [ ] **D12** Remove the synthetic share from the ring risk score, rescale the weights and review the threshold
- [x] **D13** Make ring detection work on a real Neo4j: replace the rejected projection, keep ring signals when there is no login or device data, and leave merchants out so that customers of one shop do not form a ring. The DAG task now fails on errors instead of reporting no rings
- [x] Count distinct accounts, not rows, in `cluster_signals.cypher`
- [ ] Label profiles built from generated history as synthetic. Onboarding and the profile refresh store them as `legitimate` with no tag
- [x] **D18** Fix the fraud-rings query. The API returns 503 when Neo4j fails, and the dashboard says the data is unavailable. Sample rings are gone
- [x] Replace the invented alerts in the live feed with real ones. `consumer-alerts` copies the Kafka `alerts` topic to Redis, one stream per tenant. The WebSocket now needs a 60-second ticket; before, anyone could read any tenant's feed
- [ ] Add flagged transactions to the live feed. `detection_results` events carry no tenant and no synthetic tag, so they cannot be shown safely yet (needs D16)
- [x] Send one alert per high-risk ring. Only `detect()` publishes it now
- [ ] Review the one-way flow signal: ordinary groups of accounts that rarely pay each other back can also be flagged as rings
- [ ] Rename the "precision" metric, which measures the share of synthetic rings. Report recall on injected rings
- [ ] Replace Louvain with Leiden, weighted by amount (R11)

### Score
- [ ] **D14** Read real metrics in `model_retraining_trigger.py`; do nothing when there are none
- [ ] **D15** Return "Not tested" until a minimum number of tests exists, in the API and dashboard
- [ ] Label demo data clearly in the dashboard

### Gate
- End-to-end test: with a detector that misses everything, the score falls; with one that catches everything, it rises. *Passes since 2026-12-30 (`tests/integration/test_score_loop.py`)*
- A fraud ring with no synthetic data can raise a high-risk alert
- Two tenants tested at once have independent results

---

## Sprint 13 — Make the Number Defensible (R3, R4, R10)
**Goal: every figure shows its sample size, uncertainty and scope**

### Statistics
- [ ] Wilson interval for display and exact one-sided bound for pass or fail, in a new `ml/stats/` module
- [ ] Resample by scenario, because variations of one scenario are not independent
- [ ] Choose the next scenario by uncertainty, in place of random selection
- [ ] Apply Q1 to Hard Rule 6, and update `planning/CLAUDE.md` if approved

### Coverage
- [ ] Add `f3_techniques` to the scenario schema and map the ten existing scenarios
- [ ] Store a pinned copy of MITRE F3 v1.3 with its Apache 2.0 notice
- [ ] Coverage matrix: API endpoint and dashboard view (visual rules in `BRAND.md`)

### Score version 2 and evidence
- [ ] Build version 2 beside version 1 (Q2). Never rewrite past scores
- [ ] Evidence report per tenant: scope, sample sizes, intervals, gaps, detector version, known limits
- [ ] Link audit records with hashes, so that any change is visible (supports Hard Rule 7)

### Gate
- A result of 5 out of 5 is shown as inconclusive
- Every number in the report can be traced to stored outcomes
- The statistics match published reference values in tests

---

## Sprint 14 — Test the Customer's Detector (R2, R8, R11)
**Goal: first pilot on a detector the lab did not build**

### Adapters
- [ ] `DetectorAdapter` interface: submit events, collect decisions, report version
- [ ] Batch file adapter first: export tagged events, import the alert file
- [ ] API adapter second, with timeouts and rate limits
- [ ] Written authorization stored per target. Refuse to run without it, or against production

### Reference detector
- [ ] Gradient boosting on numeric features (amount against history, speed, new payee, device age). It runs locally, with no AI call per transaction
- [ ] Compare it with the embedding detector on the same scenarios. Keep the better one as the baseline, then review `LIVE_DETECTION_ENABLED` (D2)

### Thresholds
- [ ] Conformal calibration of false alarm rates per customer segment, with scheduled recalibration
- [ ] Report recall at 0.1%, 0.5% and 1% false alarms, and false alarms per fraud caught

### Gate
- The same test pack runs on two detectors and gives comparable reports
- On held-out legitimate traffic, the measured false alarm rate is consistent with the target
- One pilot customer completes a batch test and answers the pilot questions in `docs/RESEARCH.md`

> **Checkpoint:** review pilot feedback before Sprint 15. If fraud teams would not act on the results, revise the plan before building more features.

---

## Sprint 15 — Realistic Scenarios and Money at Risk (R5, R6, R9, R13)
**Goal: tests a fraud expert accepts as realistic, with gaps expressed in money**

### Money flows
- [ ] **D17** Add an optional `receiver_account_id` to the transaction schema, compatible with existing events
- [ ] Scenario compiler: turns an AI-written plan into accounts, transfers and delays, using fixed random seeds
- [ ] Patterns: fan-in, fan-out, cycle, scatter-gather, layered chain, mule network
- [ ] Harmless look-alikes: payroll, rent collection, marketplace payouts

### Payment scams
- [ ] Add the `app_scam` attack type, plus payee age, payee-name check, active call and remote-access fields
- [ ] Scenarios: bank impersonation, romance or investment scam, invoice redirection, remote access, receiving mule

### Value and realism
- [ ] Expected loss simulation with a median and 90% range, showing the customer's assumptions
- [ ] "Largest gaps by money" in the weekly report
- [ ] Realism test comparing synthetic with real legitimate activity, run inside the customer's environment

### Gate
- Every injected money-flow pattern can be found in the graph by its ground truth
- The library covers at least 15 attack types, the target set in Sprint 10
- The realism score is published with its definition

---

## Sprint 16 — Adaptive Testing and Guidance (R7, R12, R14)
**Goal: the lab finds weaknesses on its own and proposes tested fixes**

**Starts only after Q4 is approved.**

- [ ] Safety review first: non-production targets only, limit on tries, kill switch checked before **every** try, no reusable evasion recipes in reports
- [ ] Adaptive search over amount, timing, channel and accounts. Begin with random search, then Bayesian optimization
- [ ] Metrics: recall after adaptation, evasion cost, value retained by the attack
- [ ] Diversity grid (F3 technique × channel × speed) that keeps the hardest valid scenario per cell
- [ ] Gap diagnosis: missing signal, smallest change that would be caught, suggested rule with its false alarm cost
- [ ] Sealed test set that never enters training, tuning or suggestions
- [ ] A person approves every suggested rule

### Gate
- Turning the kill switch off stops an adaptive run before its next try
- On a detector with a planted weakness, the search finds it and the suggested fix closes it on unseen scenarios

---

## Phase 2: Not Planned

Own foundation model, federated learning, graph neural networks, reinforcement learning and automatic rule deployment. The reasons are in [`docs/RESEARCH.md`](docs/RESEARCH.md).

---

## Appendix: Risk Register

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| **Framing risk**: product perceived as attack tool | Medium | Critical | Hard-code "Fraud Immunity" framing in all copy; legal review before any public materials; see CLAUDE.md Rule 1 |
| **OpenAI cost overrun** | High | High | Budget caps per DAG run, per tenant, per month; Celery task aborts if over budget |
| **Synthetic fraud escapes to prod** | Low | Critical | Dry-run flag, synthetic tagging, audit trail, kill-switch; see CLAUDE.md Rules 3 & 5 |
| **False positive rate degrades UX** | Medium | High | FP rate is a component of Immunity Score; automatic alert if FP > 2% |
| **Pinecone index staleness** | Medium | Medium | Nightly refresh job + staleness alert if profile > 30 days old |
| **Neo4j performance on large graphs** | Medium | Medium | GDS memory tuning; Louvain scoped to active accounts only (last 90 days) |
| **Regulatory scrutiny on AI-generated fraud data** | Low | High | Legal review; data never leaves tenant's logical boundary; all synthetic data labeled |
| **Score drops when real results replace demo data** | High | High | Release as version 2 beside version 1; explain the change to customers first |
| **Live detection creates an AI call per transaction** | High | High | `LIVE_DETECTION_ENABLED=false` until a local detector is proven (Sprint 14) |
| **Adaptive tests misused or run on production** | Low | Critical | Stored authorization per target, limit on tries, kill switch before each try |
