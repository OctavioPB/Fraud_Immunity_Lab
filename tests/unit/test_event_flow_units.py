"""
Event flow without live services: what the producer writes must be accepted by
every consumer, and side effects must respect their flags.
"""

import base64
import json
import unittest.mock as mock
from datetime import UTC, datetime, timedelta, timezone

import pytest

from ingestion import run
from ingestion.consumers.base_consumer import dead_letter_payload
from ingestion.consumers.transaction_consumer import TransactionConsumer
from ingestion.producers.synthetic_producer import SyntheticProducer
from ingestion.schemas.models import TransactionEvent
from ingestion.schemas.registry import load_schema, serialize
from ml.graph.graph_ingestion import GraphIngestionConsumer, decode_event


@pytest.fixture
def producer() -> SyntheticProducer:
    return SyntheticProducer()  # dry run, set by conftest


@pytest.mark.parametrize(
    ("topic", "schema", "build"),
    [
        ("transactions", "transaction_event", "build_transaction"),
        ("logins", "login_event", "build_login"),
        ("devices", "device_event", "build_device"),
    ],
)
def test_round_trip_keeps_timestamp_and_tag(
    producer: SyntheticProducer, topic: str, schema: str, build: str
) -> None:
    record = getattr(producer, build)()
    decoded = decode_event(topic, serialize(record, load_schema(schema), 1))
    assert decoded["timestamp"] == record["timestamp"]
    assert type(decoded["timestamp"]) is int
    assert decoded["metadata"]["synthetic"] == "true"


@pytest.mark.parametrize(
    "value",
    [
        1_700_000_000_123,
        datetime(2023, 11, 14, 22, 13, 20, 123000, tzinfo=UTC),
        datetime(2023, 11, 14, 22, 13, 20, 123000),  # naive means UTC
        datetime(2023, 11, 15, 0, 13, 20, 123000, tzinfo=timezone(timedelta(hours=2))),
    ],
)
def test_timestamp_forms_agree(producer: SyntheticProducer, value: object) -> None:
    event = TransactionEvent(**{**producer.build_transaction(), "timestamp": value})
    assert event.timestamp == 1_700_000_000_123


def test_zero_amount_is_not_replaced(producer: SyntheticProducer) -> None:
    assert producer.build_transaction(amount=0.0)["amount"] == 0.0


def test_dead_letter_payload_is_lossless() -> None:
    raw = bytes(range(256))
    payload = json.loads(dead_letter_payload(raw, "boom"))
    assert base64.b64decode(payload["raw_b64"]) == raw
    assert payload["error"] == "boom"


class TestLiveDetectionFlag:
    def _process(self, producer: SyntheticProducer) -> tuple[mock.MagicMock, dict]:
        base = "ingestion.consumers.base_consumer"
        with mock.patch(f"{base}.Consumer"), mock.patch(f"{base}.Producer"):
            consumer = TransactionConsumer()
        event = producer.build_transaction(
            account_id="raw-account",
            extra_metadata={
                "receiver_account_id": "raw-receiver",
                "category": "travel",
                "geo_country": "MX",
            },
        )
        target = "ml.anomaly.anomaly_pipeline.run_detection_pipeline"
        with mock.patch(target) as pipeline:
            consumer.process(event)
        return pipeline, event

    def test_off_by_default(
        self, producer: SyntheticProducer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("LIVE_DETECTION_ENABLED", raising=False)
        pipeline, _ = self._process(producer)
        pipeline.assert_not_called()

    def test_enabled_sends_only_the_token(
        self, producer: SyntheticProducer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LIVE_DETECTION_ENABLED", "true")
        pipeline, event = self._process(producer)
        pipeline.assert_called_once()
        assert pipeline.call_args.args[0]["transaction_id"] == event["transaction_id"]
        assert "raw-account" not in str(pipeline.call_args)  # Hard Rule #4
        assert "raw-receiver" not in str(pipeline.call_args)
        assert pipeline.call_args.args[0]["metadata"] == {
            "category": "travel",
            "geo_country": "MX",
            "synthetic": "true",  # Hard Rule #3
            "origin": "red_team",
        }

    @pytest.mark.parametrize("enabled", [True, False])
    def test_missing_secret_stops_the_consumer_before_it_connects(
        self, monkeypatch: pytest.MonkeyPatch, enabled: bool
    ) -> None:
        """Otherwise every event would go to the dead-letter topic."""
        monkeypatch.setenv("LIVE_DETECTION_ENABLED", str(enabled).lower())
        monkeypatch.delenv("PII_TOKEN_SECRET")
        base = "ingestion.consumers.base_consumer"
        with (
            mock.patch(f"{base}.Consumer") as connect,
            mock.patch(f"{base}.Producer"),
        ):
            if enabled:
                with pytest.raises(RuntimeError, match="PII_TOKEN_SECRET"):
                    TransactionConsumer()
                connect.assert_not_called()
            else:
                TransactionConsumer()


class TestGraphIngestion:
    def test_login_without_device_has_no_placeholder(
        self, producer: SyntheticProducer
    ) -> None:
        """A shared 'unknown' device would link every account together."""
        params = GraphIngestionConsumer(dry_run=True)._login_to_params(
            producer.build_login()
        )
        assert params["device_id"] is None

    def test_device_params_are_tokenized_and_tagged(
        self, producer: SyntheticProducer
    ) -> None:
        params = GraphIngestionConsumer(dry_run=True)._device_to_params(
            producer.build_device(account_id="raw-account")
        )
        assert params["account_id"] != "raw-account"
        assert params["synthetic"] is True

    def test_failed_write_is_retried(self, producer: SyntheticProducer) -> None:
        consumer = GraphIngestionConsumer(driver=mock.MagicMock())
        with (
            mock.patch(
                "ml.graph.graph_ingestion.GraphDB.run_query",
                side_effect=[RuntimeError("down"), []],
            ) as query,
            mock.patch("ml.graph.graph_ingestion.time.sleep"),
        ):
            assert consumer._write_with_retry("devices", producer.build_device())
        assert query.call_count == 2


def test_runner_rejects_unknown_consumer() -> None:
    with pytest.raises(SystemExit):
        run.main(["nope"])


def test_runner_starts_the_requested_consumer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = mock.MagicMock(side_effect=KeyboardInterrupt)
    monkeypatch.setitem(run.CONSUMERS, "logins", started)
    monkeypatch.setattr(run.signal, "signal", mock.MagicMock())
    assert run.main(["logins"]) == 0
    started.assert_called_once()
