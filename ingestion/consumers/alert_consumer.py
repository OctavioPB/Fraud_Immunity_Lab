"""
Alert consumer: Kafka `alerts` topic → one Redis stream per tenant.

The dashboard feed (api/routers/alerts.py) reads the stream `alerts:{tenant_id}`.
A stream keeps recent alerts, so a ring found overnight is still visible later.

Alerts without a tenant go to the dead-letter topic. Guessing one could show a
customer another customer's data.
"""

import json
import os
import time
from typing import Any

import redis
import structlog
from pydantic import BaseModel, Field

from ingestion.consumers.base_consumer import BaseConsumer

logger = structlog.get_logger(__name__)

STREAM_MAX_LENGTH = 50
_REDIS_RETRY_SECONDS = 5


class FraudRingAlert(BaseModel):
    """Alert published by CommunityDetector for a high-risk ring."""

    ring_id: str
    tenant_id: str = Field(min_length=1)
    risk_score: float = Field(ge=0, le=1)
    member_count: int
    synthetic: bool  # Hard Rule #3: required, never assumed
    detected_at_ms: int


def severity(risk_score: float) -> str:
    """Same limits as the ring colors in the dashboard."""
    if risk_score >= 0.85:
        return "high"
    return "medium" if risk_score >= 0.70 else "low"


def to_feed_event(alert: FraudRingAlert) -> dict[str, Any]:
    """Build the JSON the dashboard displays."""
    return {
        # Stable, so the dashboard can ignore a redelivered alert
        "alert_id": f"{alert.ring_id}:{alert.detected_at_ms}",
        "attack_type": "fraud_ring",
        "severity": severity(alert.risk_score),
        "risk_score": alert.risk_score,
        "account_token": None,
        "member_count": alert.member_count,
        "detected_at_ms": alert.detected_at_ms,
        "synthetic": alert.synthetic,
        "tenant_id": alert.tenant_id,
    }


class AlertConsumer(BaseConsumer):
    """Copies alerts from Kafka to the per-tenant Redis streams."""

    def __init__(self) -> None:
        super().__init__(topic=os.getenv("KAFKA_TOPIC_ALERTS", "alerts"))
        self._redis = redis.from_url(
            os.getenv("REDIS_URL", "redis://localhost:6379/0"),
            socket_connect_timeout=5,
            socket_timeout=5,
        )

    def deserialize(self, raw: bytes) -> dict[str, Any]:
        return json.loads(raw)

    def process(self, event: dict[str, Any]) -> None:
        alert = FraudRingAlert(**event)
        data = json.dumps(to_feed_event(alert))
        while True:
            try:
                self._redis.xadd(
                    f"alerts:{alert.tenant_id}",
                    {"data": data},
                    maxlen=STREAM_MAX_LENGTH,
                )
                break
            except (redis.ConnectionError, redis.TimeoutError) as exc:
                # The alert is fine, Redis is not: wait instead of dead-lettering it
                logger.warning("alert_waiting_for_redis", error=str(exc))
                time.sleep(_REDIS_RETRY_SECONDS)
        logger.info(
            "alert_forwarded",
            ring_id=alert.ring_id,
            tenant_id=alert.tenant_id,
            synthetic=alert.synthetic,
        )
