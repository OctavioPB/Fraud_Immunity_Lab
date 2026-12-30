"""
anomaly_pipeline — Celery Drift Detection Pipeline
===================================================

Celery tasks that run behavioral drift detection on every TransactionEvent
consumed from Kafka, then publish results to `KAFKA_TOPIC_DETECTION_RESULTS`.

Task graph:
  embed_transaction          ← convert TransactionEvent to text + call OpenAI embedding
      ↓
  detect_drift               ← query Pinecone clean + suspicious indexes
      ↓
  publish_detection_result   ← produce result to detection_results Kafka topic

The tasks are designed to be called from:
  1. The Kafka TransactionConsumer (_emit_for_processing callback) — hot path.
  2. The attack_orchestrator DAG trigger_detection_eval task — red-team validation path.

Celery config: broker URL from `REDIS_URL` env var; task serializer: json.

Sprint 5: end-to-end pipeline wired with real Pinecone queries.
Sprint 7: wired to Immunity Score engine for DetectionCoverage component.
"""

import json
import os
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:
    from celery import Celery, Task
    from celery.result import AsyncResult

log = structlog.get_logger(__name__)

_REDIS_URL: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
_KAFKA_BOOTSTRAP: str = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
_TOPIC_DETECTION_RESULTS: str = os.getenv(
    "KAFKA_TOPIC_DETECTION_RESULTS", "detection_results"
)
_OPENAI_MODEL: str = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-large")

# Stored with every result, to tell detectors apart
DETECTOR_NAME = "drift_detector"


# ── Celery app ─────────────────────────────────────────────────────────────────


def _make_celery_app() -> "Celery | None":
    try:
        from celery import Celery  # type: ignore[import]

        app = Celery(
            "anomaly_pipeline",
            broker=_REDIS_URL,
            backend=_REDIS_URL,
        )
        app.conf.update(
            task_serializer="json",
            accept_content=["json"],
            result_serializer="json",
            timezone="UTC",
            enable_utc=True,
            task_track_started=True,
            task_acks_late=True,  # re-queue on worker crash
            worker_prefetch_multiplier=1,  # one task at a time per worker
        )
        return app
    except ImportError:
        return None


celery_app = _make_celery_app()


def _task(*args: Any, **kwargs: Any) -> Callable[..., Any]:
    """Register a Celery task if Celery is available, else do nothing."""

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        if celery_app is not None:
            return celery_app.task(*args, **kwargs)(fn)
        return fn

    if len(args) == 1 and callable(args[0]):
        # Called without arguments: @_task
        fn = args[0]
        if celery_app is not None:
            return celery_app.task(fn)
        return fn
    return decorator


# ── Embedding helper ───────────────────────────────────────────────────────────


def _build_transaction_text(event: dict[str, Any]) -> str:
    """Serialize a TransactionEvent into text suitable for embedding."""
    lines: list[str] = []

    amount = event.get("amount", 0)
    currency = event.get("currency", "USD")
    channel = event.get("channel", "unknown")
    merchant_id = event.get("merchant_id", "")
    metadata = event.get("metadata") or {}

    lines.append(f"transaction amount: {amount:.2f} {currency}")
    lines.append(f"channel: {channel}")

    if merchant_id:
        lines.append(f"merchant: {merchant_id}")

    category = metadata.get("category", "")
    if category:
        lines.append(f"merchant category: {category}")

    geo_country = metadata.get("geo_country", "")
    if geo_country:
        lines.append(f"country: {geo_country}")

    # Time-of-day hint (from timestamp ms)
    ts_ms = event.get("timestamp", 0)
    if ts_ms:
        hour = (ts_ms // 3_600_000) % 24
        lines.append(f"hour of day: {hour}")

    # Synthetic flag preserved in text for audit trail (not in embedding semantics)
    # but excluded from embedding text to avoid polluting the feature space

    return "\n".join(lines)


def _embed_text(text: str, openai_key: str) -> list[float]:
    try:
        from openai import OpenAI  # type: ignore[import]

        client = OpenAI(api_key=openai_key)
        response = client.embeddings.create(model=_OPENAI_MODEL, input=text)
        return response.data[0].embedding
    except ImportError as exc:
        raise RuntimeError("openai package not installed.") from exc


# ── Kafka result publisher ─────────────────────────────────────────────────────


def _publish_detection_result(result_dict: dict[str, Any]) -> None:
    """Produce a detection result event to the detection_results Kafka topic."""
    try:
        from confluent_kafka import Producer  # type: ignore[import]

        producer = Producer({"bootstrap.servers": _KAFKA_BOOTSTRAP})
        producer.produce(
            topic=_TOPIC_DETECTION_RESULTS,
            key=result_dict.get("transaction_id", "unknown"),
            value=json.dumps(result_dict).encode(),
        )
        producer.flush(timeout=5)
        log.info(
            "detection_result_published",
            transaction_id=result_dict.get("transaction_id"),
            flagged=result_dict.get("flagged"),
        )
    except ImportError:
        log.error("confluent_kafka_not_installed")
    except Exception as exc:
        log.error(
            "detection_result_publish_failed",
            transaction_id=result_dict.get("transaction_id"),
            error=str(exc),
        )


# ── Celery Tasks ───────────────────────────────────────────────────────────────


@_task(name="anomaly_pipeline.embed_transaction", bind=True, max_retries=3)
def embed_transaction(
    self: "Task",
    transaction_event: dict[str, Any],
    account_token: str,
) -> dict[str, Any]:
    """
    Celery task: embed a TransactionEvent into a vector.

    Args:
        transaction_event: Raw transaction event dict from Kafka.
        account_token: Pre-tokenized account identifier (Hard Rule #4).

    Returns:
        {account_token, transaction_id, embedding, text}
    """
    transaction_id = transaction_event.get("transaction_id", "unknown")

    try:
        openai_key = os.getenv("OPENAI_API_KEY", "")
        text = _build_transaction_text(transaction_event)
        embedding = _embed_text(text, openai_key)

        log.info(
            "transaction_embedded",
            transaction_id=transaction_id,
            account_token=account_token,
            embedding_dim=len(embedding),
        )

        return {
            "account_token": account_token,
            "transaction_id": transaction_id,
            "embedding": embedding,
            "text": text,
        }
    except Exception as exc:
        log.error(
            "embed_transaction_failed",
            transaction_id=transaction_id,
            error=str(exc),
            retries=self.request.retries if hasattr(self, "request") else 0,
        )
        if hasattr(self, "retry"):
            raise self.retry(
                exc=exc, countdown=2 ** (self.request.retries + 1)
            ) from exc
        raise


@_task(name="anomaly_pipeline.detect_drift", bind=True, max_retries=3)
def detect_drift(
    self: "Task",
    embed_result: dict[str, Any],
    account_segment: str | None = None,
    tenant_id: str = "default",
    profile_vector: list[float] | None = None,
) -> dict[str, Any]:
    """
    Celery task: run drift detection on a pre-computed transaction embedding.

    Args:
        embed_result: Output of `embed_transaction` task.
        account_segment: Account segment string for threshold selection.
        tenant_id: Whose profiles to compare with.
        profile_vector: The account's profile, if it is not a stored one.

    Returns:
        Serialized DriftResult dict.
    """
    from ml.anomaly.drift_detector import DriftDetector

    account_token = embed_result["account_token"]
    transaction_id = embed_result["transaction_id"]
    embedding = embed_result["embedding"]

    try:
        detector = DriftDetector()
        result = detector.detect(
            account_token=account_token,
            transaction_id=transaction_id,
            transaction_embedding=embedding,
            account_segment=account_segment,
            tenant_id=tenant_id,
            profile_vector=profile_vector,
        )
        return detector.to_detection_event(result)
    except Exception as exc:
        log.error(
            "detect_drift_failed",
            transaction_id=transaction_id,
            error=str(exc),
        )
        if hasattr(self, "retry"):
            raise self.retry(
                exc=exc, countdown=2 ** (self.request.retries + 1)
            ) from exc
        raise


@_task(name="anomaly_pipeline.publish_detection_result", bind=True, max_retries=5)
def publish_detection_result(
    self: "Task",
    detection_event: dict[str, Any],
) -> dict[str, Any]:
    """
    Celery task: publish a detection result to the detection_results Kafka topic.

    Args:
        detection_event: Serialized DriftResult dict from `detect_drift`.

    Returns:
        {published: bool, transaction_id: str}
    """
    transaction_id = detection_event.get("transaction_id", "unknown")

    try:
        _publish_detection_result(detection_event)
        return {"published": True, "transaction_id": transaction_id}
    except Exception as exc:
        log.error(
            "publish_detection_result_failed",
            transaction_id=transaction_id,
            error=str(exc),
        )
        if hasattr(self, "retry"):
            raise self.retry(
                exc=exc, countdown=2 ** (self.request.retries + 1)
            ) from exc
        raise


# ── Chain helper ───────────────────────────────────────────────────────────────


def run_detection_pipeline(
    transaction_event: dict[str, Any],
    account_token: str,
    *,
    account_segment: str | None = None,
    tenant_id: str = "default",
    profile_vector: list[float] | None = None,
    async_mode: bool = True,
) -> "AsyncResult | dict[str, Any]":
    """
    Kick off the full detection pipeline for a transaction.

    Called from:
      - TransactionConsumer._emit_for_processing()
      - attack_orchestrator trigger_detection_eval task

    Args:
        transaction_event: Raw Kafka transaction event dict.
        account_token: Pre-tokenized account identifier.
        account_segment: Account segment for threshold selection.
        tenant_id: Whose profiles to compare with.
        profile_vector: The account's profile, if it is not a stored one.
        async_mode: If True, dispatch as async Celery chain. If False, run
            synchronously.

    Returns:
        AsyncResult (async) or detection_event dict (sync).
    """
    if async_mode and celery_app is not None:
        try:
            from celery import chain  # type: ignore[import]

            pipeline = chain(
                embed_transaction.s(transaction_event, account_token),
                detect_drift.s(account_segment, tenant_id, profile_vector),
                publish_detection_result.s(),
            )
            return pipeline.apply_async()
        except Exception as exc:
            log.error(
                "detection_pipeline_dispatch_failed",
                transaction_id=transaction_event.get("transaction_id", "unknown"),
                error=str(exc),
            )
            raise

    # Synchronous fallback (used in tests and dry-run scenarios)
    embed_result = embed_transaction(transaction_event, account_token)
    detection_event = detect_drift(
        embed_result, account_segment, tenant_id, profile_vector
    )
    publish_detection_result(detection_event)
    return detection_event


def run_scenario_detection_eval(
    scenario_id: str,
    attack_type: str,
    transactions: list[dict[str, Any]],
    *,
    tenant_id: str = "default",
    account_segment: str | None = None,
) -> dict[str, Any]:
    """
    Run the detector on the transactions a red-team scenario injected, and on ordinary
    payments of the same accounts.

    The attacked accounts are made up, so each one gets a made-up normal history to
    compare with. An injected transaction is caught or missed; an ordinary payment
    passes or raises a false alarm. Either has no answer if the detector failed. For an
    attack, no answer counts as missed in the recall (Hard Rule #6: at least 90%).

    Args:
        scenario_id: The scenario's UUID.
        attack_type: Used to label the result. The detector never sees it.
        transactions: Injected events, with tokenized accounts (Hard Rule #4).
        tenant_id: Whose detector profiles are tested.
        account_segment: Account segment for threshold selection.

    Returns:
        {scenario_id, tenant_id, attack_type, detector, eval_status, caught, missed,
         no_answer, recall, false_alarms, normal_passed, normal_no_answer,
         hard_rule_6_passed, outcomes}
    """
    from ml.anomaly.normal_behavior import simulate_account
    from ml.embeddings.profile_builder import ProfileBuilder

    builder = ProfileBuilder()
    profiles: dict[str, list[float] | None] = {}
    normal_payments: list[dict[str, Any]] = []
    for account_token in dict.fromkeys(t["account_id"] for t in transactions):
        history, new_payments = simulate_account(account_token)
        normal_payments += new_payments
        try:
            profiles[account_token] = builder.profile_vector(account_token, history)
        except Exception as exc:
            log.error(
                "scenario_eval_profile_failed",
                scenario_id=scenario_id,
                account_token=account_token,
                error=str(exc),
            )
            profiles[account_token] = None

    def is_flagged(event: dict[str, Any]) -> bool | None:
        """None means no answer."""
        profile = profiles[event["account_id"]]
        if profile is None:
            return None  # without a profile, only half the detector would be tested
        try:
            result = run_detection_pipeline(
                event,
                event["account_id"],
                account_segment=account_segment,
                tenant_id=tenant_id,
                profile_vector=profile,
                async_mode=False,
            )
            return bool(result["flagged"])
        except Exception as exc:
            log.error(
                "scenario_eval_detection_failed",
                scenario_id=scenario_id,
                transaction_id=event["transaction_id"],
                error=str(exc),
            )
            return None

    outcomes: list[dict[str, Any]] = []
    for events, is_attack, decisions in (
        (transactions, True, {True: "caught", False: "missed"}),
        (normal_payments, False, {True: "false_alarm", False: "passed"}),
    ):
        for event in events:
            started = time.monotonic()
            flagged = is_flagged(event)
            outcomes.append(
                {
                    "transaction_id": event["transaction_id"],
                    "is_attack": is_attack,
                    "decision": (
                        "no_answer" if flagged is None else decisions[flagged]
                    ),
                    "latency_ms": round((time.monotonic() - started) * 1000),
                }
            )

    def count(is_attack: bool, decision: str) -> int:
        return sum(
            o["is_attack"] is is_attack and o["decision"] == decision for o in outcomes
        )

    counts = {
        "caught": count(True, "caught"),
        "missed": count(True, "missed"),
        "no_answer": count(True, "no_answer"),
        "false_alarms": count(False, "false_alarm"),
        "normal_passed": count(False, "passed"),
        "normal_no_answer": count(False, "no_answer"),
    }
    recall = counts["caught"] / len(transactions) if transactions else 0.0
    if not transactions:
        eval_status = "no_transactions"
    elif counts["no_answer"] == len(transactions):
        eval_status = "no_answer"
    else:
        eval_status = "complete"

    log.info(
        "scenario_detection_eval_complete",
        scenario_id=scenario_id,
        tenant_id=tenant_id,
        attack_type=attack_type,
        eval_status=eval_status,
        recall=round(recall, 4),
        **counts,
    )

    return {
        "scenario_id": scenario_id,
        "tenant_id": tenant_id,
        "attack_type": attack_type,
        "detector": DETECTOR_NAME,
        "eval_status": eval_status,
        **counts,
        "recall": round(recall, 4),
        "hard_rule_6_passed": recall >= 0.90,
        "outcomes": outcomes,
    }
