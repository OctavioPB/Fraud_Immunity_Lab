"""
Transaction event consumer.

Consumes from KAFKA_TOPIC_TRANSACTIONS, validates each event against the
TransactionEvent Avro schema and Pydantic model, then emits validated events
for downstream ML processing (behavioral drift, anomaly detection).

Malformed or schema-invalid events are routed to the dead-letter topic.
"""

import os
from typing import TYPE_CHECKING, Any

import structlog

from ingestion.consumers.base_consumer import BaseConsumer
from ingestion.schemas.models import TransactionEvent
from ingestion.schemas.registry import deserialize, load_schema

if TYPE_CHECKING:
    from ml.embeddings.pii_tokenizer import PIITokenizer

logger = structlog.get_logger(__name__)

_SCHEMA = load_schema("transaction_event")

# Only these details are queued for detection. Others can identify people, such as
# the receiver's account number.
_QUEUED_METADATA = frozenset({"category", "geo_country", "synthetic", "origin"})


def live_detection_enabled() -> bool:
    """
    True when LIVE_DETECTION_ENABLED=true. Off by default: the current detector
    makes one paid embedding call per transaction.
    """
    return os.getenv("LIVE_DETECTION_ENABLED", "false").strip().lower() == "true"


class TransactionConsumer(BaseConsumer):
    """Consumes and validates transaction events from Kafka."""

    def __init__(self) -> None:
        # Created before connecting: a missing secret must stop the consumer, not
        # send every event to the dead-letter topic
        self._tokenizer = self._create_tokenizer() if live_detection_enabled() else None
        topic = os.getenv("KAFKA_TOPIC_TRANSACTIONS", "transactions")
        super().__init__(topic=topic)

    @staticmethod
    def _create_tokenizer() -> "PIITokenizer":
        from ml.embeddings.pii_tokenizer import PIITokenizer

        return PIITokenizer()

    def deserialize(self, raw: bytes) -> dict[str, Any]:
        return deserialize(raw, _SCHEMA)

    def process(self, event: dict[str, Any]) -> None:
        validated = TransactionEvent(**event)
        # Never log the account ID (Hard Rule #4): the event ID is enough to find it
        log = logger.bind(
            transaction_id=validated.transaction_id,
            amount=validated.amount,
            currency=validated.currency,
            channel=validated.channel,
            synthetic=validated.is_synthetic,
        )

        if validated.is_synthetic:
            log.info("synthetic_transaction_received")
        else:
            log.info("transaction_received")

        self._emit_for_processing(validated)

    def _emit_for_processing(self, event: TransactionEvent) -> None:
        """
        Queue the validated event for behavioral drift detection (Celery).

        Does nothing unless LIVE_DETECTION_ENABLED=true. A dispatch failure
        propagates, so the event reaches the dead-letter topic.
        """
        if self._tokenizer is None:
            logger.debug("live_detection_disabled", transaction_id=event.transaction_id)
            return

        from ml.anomaly.anomaly_pipeline import run_detection_pipeline

        # Hard Rule #4: raw account IDs never leave this process
        account_token = self._tokenizer.tokenize(event.account_id)
        payload = {
            **event.model_dump(),
            "account_id": account_token,
            "metadata": {
                k: v for k, v in event.metadata.items() if k in _QUEUED_METADATA
            },
        }
        run_detection_pipeline(
            payload,
            account_token,
            account_segment=event.metadata.get("segment"),
            async_mode=True,
        )
        logger.info(
            "transaction_queued_for_detection",
            transaction_id=event.transaction_id,
            synthetic=event.is_synthetic,
        )
