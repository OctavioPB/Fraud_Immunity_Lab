# API reference

> Technical reference for [Fraud Immunity Lab](../README.md).

## API Reference

Interactive docs available at [http://localhost:8000/docs](http://localhost:8000/docs) once the stack is running.

| Endpoint | Description |
|---|---|
| `GET /immunity-score` | Current score + component breakdown |
| `GET /immunity-score/history?days=30` | Score time series |
| `GET /immunity-score/scenarios` | Attack scenario coverage report |
| `GET /fraud-rings` | Detected fraud ring clusters |
| `GET /alerts` | Real-time alert feed |
| `POST /tenants` | Provision a new tenant |
| `GET /tenants/{id}/spend` | LLM cost tracking |
| `GET /reports/{id}/weekly` | Structured weekly report |
| `POST /feedback/nps` | NPS score submission |
| `GET /health` | Service health check |
| `GET /metrics` | Prometheus metrics |

All endpoints (except `/health`, `/metrics`, `/auth/token`) require a valid JWT. Requests are rate-limited per tenant per endpoint via Redis.
