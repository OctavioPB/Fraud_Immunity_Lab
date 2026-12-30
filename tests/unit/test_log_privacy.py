"""Raw account numbers must never reach the logs (Hard Rule #4)."""

import unittest.mock as mock
from typing import Any

import pytest
from structlog.testing import capture_logs

from ingestion.consumers.device_consumer import DeviceConsumer
from ingestion.consumers.login_consumer import LoginConsumer
from ingestion.consumers.transaction_consumer import TransactionConsumer
from ingestion.producers.synthetic_producer import SyntheticProducer

ACCOUNT = "4111222233334444"
CASES = [
    (TransactionConsumer, "build_transaction", "transaction_id"),
    (LoginConsumer, "build_login", "session_id"),
    (DeviceConsumer, "build_device", "device_id"),
]


def _run(consumer_class: type, event: dict[str, Any]) -> list[dict[str, Any]]:
    """Send one event through the real consume loop and return what it logs."""
    base = "ingestion.consumers.base_consumer"
    message = mock.MagicMock()
    message.error.return_value = None
    message.value.return_value = b"raw"
    with mock.patch(f"{base}.Consumer") as kafka, mock.patch(f"{base}.Producer"):
        kafka.return_value.poll.side_effect = [message, KeyboardInterrupt]
        consumer = consumer_class()
        with (
            mock.patch.object(consumer, "deserialize", return_value=event),
            mock.patch("ml.anomaly.anomaly_pipeline.run_detection_pipeline"),
            capture_logs() as logs,
            pytest.raises(KeyboardInterrupt),
        ):
            consumer.run()
    return logs


@pytest.mark.parametrize("synthetic", ["true", "false"])
@pytest.mark.parametrize(("consumer_class", "build", "event_id"), CASES)
def test_valid_event(
    monkeypatch: pytest.MonkeyPatch,
    consumer_class: type,
    build: str,
    event_id: str,
    synthetic: str,
) -> None:
    monkeypatch.setenv("LIVE_DETECTION_ENABLED", "true")
    event = getattr(SyntheticProducer(dry_run=True), build)(account_id=ACCOUNT)
    event["metadata"]["synthetic"] = synthetic
    logs = _run(consumer_class, event)
    assert "event_processing_failed" not in [entry["event"] for entry in logs]
    assert ACCOUNT not in str(logs)
    assert event[event_id] in str(logs)  # the event can still be found


@pytest.mark.parametrize(("consumer_class", "build", "event_id"), CASES)
@pytest.mark.parametrize("problem", ["missing_field", "wrong_type"])
def test_invalid_event(
    consumer_class: type, build: str, event_id: str, problem: str
) -> None:
    event = getattr(SyntheticProducer(dry_run=True), build)(account_id=ACCOUNT)
    if problem == "missing_field":
        event = {"account_id": ACCOUNT}
    else:
        event["account_id"] = int(ACCOUNT)
    logs = _run(consumer_class, event)
    failure = next(e for e in logs if e["event"] == "event_processing_failed")
    assert ACCOUNT not in str(logs)
    # The field at fault is still named
    assert (event_id if problem == "missing_field" else "account_id") in failure[
        "error"
    ]
