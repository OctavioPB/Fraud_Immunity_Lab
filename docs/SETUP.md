# Setup and first run

> Technical reference for [Fraud Immunity Lab](../README.md).

## Prerequisites

| Tool | Minimum Version |
|---|---|
| Docker + Docker Compose v2 | Docker 24+ |
| Python | 3.11+ |
| Node.js | 20+ |
| GNU Make | Any (`choco install make` on Windows) |
| OpenAI API key | — |
| Pinecone account + API key | — |

> Neo4j, Kafka, Airflow, Redis, and PostgreSQL all run in Docker — no local installation needed for those.

## Installation

### 1. Clone and configure environment

```bash
git clone https://github.com/OctavioPB/Fraud_Immunity_Lab.git
cd Fraud_Immunity_Lab

cp .env.example .env
```

Open `.env` and fill in the required values:

```bash
# Required — the stack will not start without these
OPENAI_API_KEY=sk-...
PINECONE_API_KEY=...
PINECONE_ENVIRONMENT=us-east-1-aws    # or your region

# Required — the API refuses to start without private values for both
API_SECRET_KEY=<generate: openssl rand -hex 32>
DASHBOARD_ADMIN_PASSWORD=<choose your own>

# Required — Airflow refuses to start without private values for both
AIRFLOW_PASSWORD=<choose your own>
AIRFLOW__WEBSERVER__SECRET_KEY=<generate: openssl rand -hex 32>

# Required — protects stored account numbers; graph ingestion refuses to start without it.
# Back it up: a new value changes every token, so stored data must be rebuilt
PII_TOKEN_SECRET=<generate: openssl rand -hex 32>

# Defaults work for local dev — change for staging/prod
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=password
DATABASE_URL=postgresql://airflow:airflow@localhost:5432/airflow
REDIS_URL=redis://localhost:6379/0

# Safety flags — leave as-is for local dev
RED_TEAM_ENABLED=true
SYNTHETIC_INJECTION_DRY_RUN=false
```

See `.env.example` for the full variable reference with documentation.

### 2. Install Python dependencies

```bash
python -m venv .venv
source .venv/bin/activate          # macOS/Linux
# .venv\Scripts\Activate.ps1      # Windows (PowerShell)
pip install -r requirements.txt
```

### 3. Install dashboard dependencies

```bash
cd dashboard
npm install
cd ..
```

### 4. Start the local stack

```bash
make up
```

This starts all services (Kafka, Zookeeper, Airflow, Neo4j, Redis, PostgreSQL, FastAPI, Next.js) with health checks. First run takes 2–3 minutes to pull images.

Only the API (8000) and the dashboard (3000) can be reached from other computers. The other services accept connections from this computer only, because several have no login. To reach one from elsewhere, use an SSH tunnel, for example `ssh -L 7474:localhost:7474 -L 7687:localhost:7687 <user>@<host>`.

### 5. Seed topics, indexes, and graph constraints

```bash
make seed
```

Creates Kafka topics, Pinecone index namespaces, and Neo4j uniqueness constraints.

### 6. Check the drift detector's limit (optional)

The detector flags a payment whose similarity to the customer's profile is below 0.85. This has not been checked with real embeddings, so it may flag ordinary payments too. To check it, set `OPENAI_API_KEY` in `.env` and run this from the repository folder, in the environment from step 2:

```bash
python -m ml.anomaly.check_threshold          # free: shows the size and cost
python -m ml.anomaly.check_threshold --pay    # calls OpenAI, under one cent
```

It uses made-up customers and attacks, stores nothing, and does not need the local stack. The last lines say whether to keep the limit, change it, or change how the detector compares payments.

## Quick Start

Once `make up && make seed` completes:

### View the dashboard

Open [http://localhost:3000](http://localhost:3000)

Login: `admin` / password from `DASHBOARD_ADMIN_PASSWORD` in your `.env`

![Login page](img/login.png)

A new installation has tested nothing, but it still shows about 49. The points come from an assumed 5% false-alarm rate and from having no old profiles. Read it as "not tested", not as a result.

![Dashboard of a new installation, with a score of 49](img/untested.png)

### Load demo data (optional)

Open [http://localhost:3000/admin](http://localhost:3000/admin) and choose **Generate demo data** to fill the dashboard with sample values. **Clear tenant data** deletes everything stored for the tenant, not only the demo values. The demo score (87) is written directly. No detector is run to obtain it.

![Admin page, where demo data is loaded and cleared](img/admin.png)

### Get your Immunity Score via API

```bash
# Get a JWT
TOKEN=$(curl -s -X POST http://localhost:8000/auth/token \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"<DASHBOARD_ADMIN_PASSWORD>","tenant_id":"default"}' \
  | jq -r .access_token)

# Fetch the score
curl -s -H "Authorization: Bearer $TOKEN" \
  http://localhost:8000/immunity-score | jq '{score, components}'
```

Expected on a fresh install (no red-team runs yet):

```json
{
  "score": 48.5,
  "components": {
    "detection_coverage": 0.0,
    "false_positive_health": 0.95,
    "model_freshness": 1.0,
    "scenario_diversity": 0.0
  }
}
```

### Run your first red-team attack cycle

```bash
# Trigger the attack orchestrator DAG
airflow dags trigger attack_orchestrator \
  --conf '{"tenant_id": "default"}'

# Or via Airflow UI: http://localhost:8080
# Login: admin / AIRFLOW_PASSWORD from .env
```

The DAG generates synthetic fraud scenarios, injects them and runs a detection check. A live run then updates the Immunity Score (see [how attack results count](IMMUNITY_SCORE.md#how-attack-results-count)); a dry run does not. Add `"scenario_yaml": "07_phishing_spear.yaml"` to `--conf` to choose the attack.

> **Cost:** unless dry run is on, each run makes paid OpenAI calls, and the DAG repeats every 6 hours while it is active. See [Safety](SAFETY.md).

### Onboard a new tenant

```bash
# Provision
curl -s -X POST http://localhost:8000/tenants \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"tenant_id": "acme-bank", "display_name": "ACME Bank NA", "monthly_llm_budget_usd": 150.0}' \
  | jq .

# Trigger onboarding pipeline
airflow dags trigger onboarding_dag \
  --conf '{"tenant_id": "acme-bank", "history_days": 90}'
```

## Make Targets

```
make up       Start all Docker services
make down     Stop and remove all containers
make seed     Create Kafka topics, Pinecone namespaces, Neo4j constraints
make migrate  Apply database migrations (make up already does this)
make test     Run unit + integration test suite
make lint     Run Ruff (Python) + ESLint (TypeScript)
make format   Run Black + Prettier
```
