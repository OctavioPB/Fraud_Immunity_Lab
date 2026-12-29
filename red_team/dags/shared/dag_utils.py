"""
Shared utilities for all red_team and ml DAGs.

Design rules:
  - Secrets come from Airflow Connections/Variables first, env vars as fallback.
  - RED_TEAM_ENABLED is always checked via get_red_team_enabled(), never raw os.getenv.
  - All functions are safe to import at DAG parse time (no heavy I/O at module level).
"""

import json
import os
import urllib.request
from collections.abc import Callable
from typing import Any

import structlog

from ingestion.dry_run import DRY_RUN_FLAG, parse_dry_run

logger = structlog.get_logger(__name__)


# ── Safety flags ──────────────────────────────────────────────────────────────


def _read_airflow_variable(name: str) -> str | None:
    """
    Return an Airflow Variable, or None if it is not set or Airflow is not installed.
    Raises if it cannot be read.

    `Variable.get` is unsuitable for safety flags: when a backend fails it logs the
    error and returns the default, so an outage looks the same as "not set".
    """
    try:
        import airflow  # noqa: F401
    except ModuleNotFoundError as exc:
        if exc.name == "airflow":
            return None
        raise

    from airflow.configuration import ensure_secrets_loaded
    from airflow.models import Variable
    from airflow.utils.session import create_session

    for backend in ensure_secrets_loaded():
        value = backend.get_variable(key=name)
        if value is not None:
            return value

    # A value encrypted with another Fernet key also comes back as None
    with create_session() as session:
        if session.query(Variable.id).filter(Variable.key == name).first():
            raise RuntimeError(
                f"Airflow Variable {name} is set but has no usable value"
            )
    return None


def _read_flag(name: str, *, if_unreadable: bool, parse: Callable[[str], bool]) -> bool:
    """Read a flag from Airflow, else the env var. Failed reads give the safe value."""
    try:
        value = _read_airflow_variable(name)
    except Exception as exc:
        logger.error(
            "safety_flag_unreadable", flag=name, using=if_unreadable, error=str(exc)
        )
        return if_unreadable
    if value is None:
        value = os.getenv(name, "false")
    return parse(value)


# ── Kill-switch ───────────────────────────────────────────────────────────────


def get_red_team_enabled() -> bool:
    """
    Read RED_TEAM_ENABLED from Airflow Variable (preferred) or env var (fallback).
    Airflow Variable takes precedence so ops can flip the switch without redeploying.
    If Airflow cannot be read, red-teaming is off, whatever the env var says.
    Hard Rule #5: this is the canonical check — use nowhere else.
    """
    return _read_flag(
        "RED_TEAM_ENABLED",
        if_unreadable=False,
        parse=lambda value: value.strip().lower() == "true",
    )


def assert_red_team_enabled() -> None:
    """
    Raise AirflowSkipException if RED_TEAM_ENABLED is not true.
    Call this as the first statement of any red-team task.
    """
    if not get_red_team_enabled():
        try:
            from airflow.exceptions import AirflowSkipException

            raise AirflowSkipException(
                "RED_TEAM_ENABLED is not 'true' — skipping red-team task. "
                "Set the Airflow Variable 'RED_TEAM_ENABLED' to 'true' to enable. "
                "(Hard Rule #5)"
            )
        except ImportError as exc:
            raise RuntimeError(
                "RED_TEAM_ENABLED is not 'true'. Red-team tasks are disabled."
            ) from exc


# ── Budget cap ────────────────────────────────────────────────────────────────


def get_budget_cap_usd() -> float:
    """Read per-DAG-run LLM budget from Airflow Variable, default $5.00."""
    try:
        from airflow.models import Variable

        return float(Variable.get("AGENT_BUDGET_USD_PER_RUN", default_var="5.0"))
    except Exception:
        return float(os.getenv("AGENT_BUDGET_USD_PER_SESSION", "5.0"))


def get_detection_recall_threshold() -> float:
    """Recall threshold below which ML retraining is triggered. Default 0.90."""
    try:
        from airflow.models import Variable

        return float(Variable.get("DETECTION_RECALL_THRESHOLD", default_var="0.90"))
    except Exception:
        return 0.90


# ── Connection helpers ────────────────────────────────────────────────────────


def get_kafka_bootstrap() -> str:
    """Kafka bootstrap servers from Airflow Connection 'kafka_default' or env."""
    try:
        from airflow.hooks.base import BaseHook

        conn = BaseHook.get_connection("kafka_default")
        return f"{conn.host}:{conn.port or 9092}"
    except Exception:
        return os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")


def get_openai_api_key() -> str:
    """OpenAI API key from Airflow Connection 'openai_default' or env."""
    try:
        from airflow.hooks.base import BaseHook

        conn = BaseHook.get_connection("openai_default")
        return conn.password or ""
    except Exception:
        return os.getenv("OPENAI_API_KEY", "")


def get_schema_registry_url() -> str:
    """Schema Registry URL from Airflow Connection or env."""
    try:
        from airflow.hooks.base import BaseHook

        conn = BaseHook.get_connection("schema_registry_default")
        return f"http://{conn.host}:{conn.port or 8081}"
    except Exception:
        return os.getenv("SCHEMA_REGISTRY_URL", "http://localhost:8081")


# ── DAG-run metadata ──────────────────────────────────────────────────────────


def get_dag_run_id(context: dict[str, Any] | None = None) -> str | None:
    """Extract DAG run ID from the Airflow task context, or return None."""
    if context is None:
        return None
    dag_run = context.get("dag_run")
    if dag_run is None:
        return None
    return str(getattr(dag_run, "run_id", None))


# ── Dry-run flag ──────────────────────────────────────────────────────────────


def is_dry_run() -> bool:
    """
    True unless SYNTHETIC_INJECTION_DRY_RUN is "false" or not set at all.
    In a dry run, events are logged, not sent.
    If Airflow cannot be read, this is a dry run, whatever the env var says.
    """
    return _read_flag(DRY_RUN_FLAG, if_unreadable=True, parse=parse_dry_run)


# ── Webhooks ───────────────────────────────────────────────────────────────────


def post_webhook(url: str, payload: dict[str, Any], timeout: float = 5) -> None:
    """POST JSON to a webhook. Only http(s) URLs: urllib would also open file://."""
    if not url.startswith(("http://", "https://")):
        raise ValueError("Webhook URL must start with http:// or https://")

    req = urllib.request.Request(  # noqa: S310 - scheme checked above
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout):  # noqa: S310 - checked above
        pass
