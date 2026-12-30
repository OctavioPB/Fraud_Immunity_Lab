# Architecture

> Technical reference for [Fraud Immunity Lab](../README.md).

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                   Next.js Dashboard                      │
│   Immunity Score · Fraud Ring Graph · Real-time Alerts  │
└───────────────────────────┬─────────────────────────────┘
                            │ REST + WebSocket
┌───────────────────────────▼─────────────────────────────┐
│                    FastAPI (api/)                         │
│   /immunity-score · /fraud-rings · /alerts · /tenants   │
│   JWT auth · per-tenant rate limiting · Prometheus       │
└──┬──────────────┬─────────────────┬──────────────────────┘
   │              │                 │
┌──▼──┐      ┌───▼───┐        ┌────▼────┐
│Redis│      │Pinecone│        │  Neo4j  │
│Cache│      │Vectors │        │  Graph  │
└──┬──┘      └───┬───┘        └────┬────┘
   │              │                 │
┌──▼──────────────▼─────────────────▼──────────────────────┐
│                   Apache Kafka                             │
│  transactions · login_events · devices · synthetic_audit  │
└───────────────────────────┬───────────────────────────────┘
                            │
┌───────────────────────────▼─────────────────────────────┐
│                Apache Airflow (red_team/)                 │
│  attack_orchestrator · scenario_coverage_dag             │
│  community_detection_dag · profile_refresh_dag           │
│  onboarding_dag · weekly_report_dag                      │
└──────────┬──────────────────────────────────────────────┘
           │
┌──────────▼──────────────┐
│   LLM Attacker Agents   │
│  phishing · laundering  │
│  account_takeover       │
└─────────────────────────┘
```

## Tech Stack

| Layer | Technology | Version |
|---|---|---|
| **Event Streaming** | Apache Kafka + Zookeeper | Confluent 7.7.1 |
| **Orchestration** | Apache Airflow | 2.10.3 (Python 3.11) |
| **Vector Store** | Pinecone | `text-embedding-3-large` embeddings |
| **Graph Database** | Neo4j + GDS (Louvain) | Community / Enterprise |
| **API** | FastAPI | Python 3.11+ |
| **Task Queue** | Celery + Redis | — |
| **Database** | PostgreSQL | 15+ |
| **Dashboard** | Next.js 14 (App Router) | Node 20+ |
| **Attacker Agents** | OpenAI GPT-4o | via API |
| **Anomaly Detection** | Isolation Forest + cosine distance | scikit-learn |
| **Observability** | Prometheus + Grafana | — |
| **Container Runtime** | Docker Compose | v2 |

## Project Structure

```
fraud-immunity-lab/
├── api/                    FastAPI — Immunity Score, alerts, fraud rings, tenants
│   ├── routers/            Route handlers (immunity_score, alerts, fraud_rings, ...)
│   ├── middleware/         JWT auth, rate limiting, request logging
│   └── services/           ScoreCalculator, CostTracker, TenantProvisioner
├── red_team/               Synthetic attack generation and orchestration
│   ├── dags/               Airflow DAGs (attack_orchestrator, onboarding_dag, ...)
│   ├── agents/             LLM attacker agents (phishing, laundering, account_takeover)
│   └── scenarios/          Parameterized YAML attack scenario library (10+ types)
├── ml/                     Detection and graph intelligence
│   ├── embeddings/         Pinecone profile builder + synthetic injector
│   ├── anomaly/            Behavioral drift detector
│   └── graph/              Neo4j ingestion + Louvain community detection
├── ingestion/              Kafka consumers (transactions, logins, devices)
├── dashboard/              Next.js 14 dashboard (App Router)
│   ├── app/                Pages and layouts
│   ├── components/         ImmunityScoreHero, FraudRingVisualizer, AlertFeed, ...
│   └── lib/                Typed API client
├── tests/
│   ├── unit/               Fast tests, all external calls mocked
│   ├── integration/        Hits real services — tag: @pytest.mark.integration
│   └── red_team/           Validates synthetic fraud is detectable (build gate)
├── infra/
│   ├── RUNBOOK.md          Secret rotation and emergency procedures
│   ├── PENTEST.md          Penetration test checklist
│   ├── LAUNCH_CHECKLIST.md Production launch gate
│   └── INCIDENT_RESPONSE.md On-call runbooks
├── docs/
│   └── CUSTOMER_GUIDE.md   Customer-facing guide: Immunity Score, dashboard, FAQ
├── docker-compose.yml
├── Makefile
├── CLAUDE.md               Agent constitution — seven non-negotiable hard rules
└── PLAN.md                 Sprint roadmap (source of truth for delivery)
```
