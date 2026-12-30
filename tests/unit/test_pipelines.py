"""Unit tests for the consumer loops, migrations runner, registry and detection."""

import json
import types
import unittest.mock as mock
from typing import Any

import pytest
from confluent_kafka import KafkaError, KafkaException

from api.db import migrate
from ingestion import run as consumer_runner
from ingestion.consumers.base_consumer import BaseConsumer
from ingestion.producers.synthetic_producer import SyntheticProducer
from ingestion.schemas.registry import SchemaRegistry, load_schema, serialize
from ml.anomaly import anomaly_pipeline
from ml.anomaly.drift_detector import DriftDetector
from ml.embeddings.profile_builder import ProfileBuilder
from ml.graph.graph_ingestion import GraphIngestionConsumer
from tests.unit.fakes import FakeKafka, FakeRedis, fake_postgres


def _message(value: bytes = b"", topic: str = "t", error: int | None = None) -> Any:
    err = types.SimpleNamespace(code=lambda: error) if error is not None else None
    return types.SimpleNamespace(
        value=lambda: value, topic=lambda: topic, error=lambda: err
    )


class _Consumer(BaseConsumer):
    seen: list[dict]

    def deserialize(self, raw: bytes) -> dict[str, Any]:
        return json.loads(raw)

    def process(self, event: dict[str, Any]) -> None:
        self.seen.append(event)


class TestConsumerLoop:
    @pytest.fixture
    def consumer(self):
        base = "ingestion.consumers.base_consumer"
        with mock.patch(f"{base}.Consumer"), mock.patch(f"{base}.Producer") as producer:
            producer.return_value = FakeKafka()
            consumer = _Consumer("events")
        consumer.seen = []
        return consumer

    def test_bad_events_go_to_the_dead_letter_topic(self, consumer: _Consumer) -> None:
        good, bad = _message(b'{"id": 1}'), _message(b"not json")
        consumer._consumer.poll.side_effect = [
            None,
            _message(error=KafkaError._PARTITION_EOF),
            bad,
            good,
            KeyboardInterrupt,
        ]
        with pytest.raises(KeyboardInterrupt):
            consumer.run()

        assert consumer.seen == [{"id": 1}]
        [(topic, value)] = consumer._dlq_producer.sent
        assert topic == "events.dead_letter"
        assert json.loads(value)["raw"] == "not json"
        committed = [
            c.kwargs["message"] for c in consumer._consumer.commit.call_args_list
        ]
        assert committed == [bad, good]
        consumer._consumer.close.assert_called_once()

    def test_serious_errors_stop_the_consumer(self, consumer: _Consumer) -> None:
        consumer._consumer.poll.side_effect = [_message(error=KafkaError._FATAL)]
        with pytest.raises(KafkaException):
            consumer.run()
        consumer._consumer.close.assert_called_once()


class TestGraphIngestionLoop:
    def test_writes_dead_letters_and_commits(self) -> None:
        record = SyntheticProducer(dry_run=True).build_transaction()
        good = _message(
            serialize(record, load_schema("transaction_event"), 1), "transactions"
        )
        bad = _message(b"broken", "transactions")
        broker = FakeKafka()
        with (
            mock.patch("confluent_kafka.Consumer") as consumer_cls,
            mock.patch("confluent_kafka.Producer", return_value=broker),
            mock.patch("ml.graph.graph_ingestion.time.sleep"),
            mock.patch("ml.graph.graph_ingestion.GraphDB.run_query") as run_query,
        ):
            consumer_cls.return_value.poll.side_effect = [None, good, bad, good]
            run_query.side_effect = [[]] + [OSError("no graph")] * 3
            stats = GraphIngestionConsumer(driver=mock.MagicMock()).run(max_messages=3)

        assert stats.transactions_written == 1
        assert stats.dlq_sent == 1  # only the failed write, after three attempts
        assert broker.topics() == ["transactions.dead_letter"]
        assert consumer_cls.return_value.commit.call_count == 3
        consumer_cls.return_value.close.assert_called_once()


class TestConsumerRunner:
    @pytest.mark.parametrize(
        ("name", "target"),
        [
            (
                "transactions",
                "ingestion.consumers.transaction_consumer.TransactionConsumer",
            ),
            ("logins", "ingestion.consumers.login_consumer.LoginConsumer"),
            ("devices", "ingestion.consumers.device_consumer.DeviceConsumer"),
            ("graph", "ml.graph.graph_ingestion.GraphIngestionConsumer"),
            ("alerts", "ingestion.consumers.alert_consumer.AlertConsumer"),
        ],
    )
    def test_starts_the_named_consumer(self, name: str, target: str) -> None:
        with mock.patch(target) as cls, mock.patch("signal.signal"):
            cls.return_value.run.side_effect = KeyboardInterrupt  # a clean stop
            assert consumer_runner.main([name]) == 0
        cls.return_value.run.assert_called_once()


class TestSchemaRegistry:
    def test_ids_are_cached(self) -> None:
        registry = SchemaRegistry("http://registry/")
        with mock.patch("requests.post") as post, mock.patch("requests.get") as get:
            post.return_value.json.return_value = {"id": 7}
            get.return_value.json.return_value = {"id": 9}
            assert registry.register("a", {}) == 7
            assert registry.register("a", {}) == 7
            assert registry.get_schema_id("a") == 7
            assert registry.get_schema_id("b") == 9
            assert registry.get_schema_id("b") == 9
        post.assert_called_once()
        assert get.call_args.args == ("http://registry/subjects/b/versions/latest",)


class TestMigrate:
    def test_applies_only_new_files(self, tmp_path) -> None:
        (tmp_path / "0001_first.sql").write_text("CREATE 1")
        (tmp_path / "0002_second.sql").write_text("CREATE 2")
        conn = fake_postgres([("0001",)])
        assert migrate.migrate(conn, tmp_path) == ["0002"]
        statements = [
            c.args[0] for c in conn.cursor.return_value.execute.call_args_list
        ]
        assert "CREATE 2" in statements
        assert "CREATE 1" not in statements

    def test_connection_is_closed_on_failure(self) -> None:
        conn = fake_postgres()
        with (
            mock.patch("psycopg2.connect", return_value=conn),
            mock.patch.object(migrate, "migrate", side_effect=OSError("bad SQL")),
            pytest.raises(OSError, match="bad SQL"),
        ):
            migrate.main()
        conn.close.assert_called_once()


class TestDetectionPipeline:
    _EVENT = {"transaction_id": "tx", "amount": 10.0}

    def _run(self, clean: list[float], suspicious: float):
        """A purchase embedded as [1, 0], against the account's `clean` profile."""
        indexes = {"clean-profiles": mock.Mock(), "suspicious-profiles": mock.Mock()}
        indexes["clean-profiles"].fetch.return_value = {
            "vectors": {"tok": {"values": clean}}
        }
        indexes["clean-profiles"].query.return_value = {"matches": []}
        indexes["suspicious-profiles"].query.return_value = {
            "matches": [{"id": "s", "score": suspicious, "metadata": {}}]
        }
        broker, redis = FakeKafka(), FakeRedis()
        with (
            mock.patch("openai.OpenAI") as openai_cls,
            mock.patch("pinecone.Pinecone") as pinecone,
            mock.patch("redis.from_url", return_value=redis),
            mock.patch("confluent_kafka.Producer", return_value=broker),
        ):
            pinecone.return_value.Index.side_effect = indexes.__getitem__
            create = openai_cls.return_value.embeddings.create
            create.return_value.data = [mock.Mock(embedding=[1.0, 0.0])]
            result = anomaly_pipeline.run_detection_pipeline(
                self._EVENT, "tok", async_mode=False
            )
        return result, broker, redis

    def test_normal_purchase(self) -> None:
        result, broker, redis = self._run(clean=[1.0, 0.0], suspicious=0.0)
        assert result["flagged"] is False
        assert broker.topics() == ["detection_results"]
        assert json.loads(broker.sent[0][1])["transaction_id"] == "tx"
        assert json.loads(redis.data["drift_profile:default:tok"]) == [1.0, 0.0]

    @pytest.mark.parametrize("clean", [[0.5, 1.0], [0.0, 1.0], [-1.0, 0.0]])
    def test_unusual_purchase_is_flagged(self, clean: list[float]) -> None:
        """Including one with nothing in common, which once passed as "no profile"."""
        result, _, _ = self._run(clean=clean, suspicious=0.0)
        assert result["flagged"] is True

    def test_known_fraud_pattern_is_flagged(self) -> None:
        result, _, _ = self._run(clean=[1.0, 0.0], suspicious=0.99)
        assert result["flagged"] is True

    def test_cached_profile_skips_pinecone(self) -> None:
        detector = DriftDetector()
        detector._redis = FakeRedis({"drift_profile:default:tok": "[0.5]"})
        with mock.patch("pinecone.Pinecone") as pinecone:
            assert detector._fetch_clean_profile_vector("tok", "") == [0.5]
        pinecone.assert_not_called()

    def test_failed_publish_does_not_raise(self) -> None:
        with mock.patch("confluent_kafka.Producer", side_effect=OSError("down")):
            anomaly_pipeline._publish_detection_result({"transaction_id": "tx"})


class TestProfileStaleness:
    def _check(self, profile: dict | None) -> dict:
        builder = ProfileBuilder(dry_run=False)
        token = builder._tokenizer.tokenize("acct")
        with mock.patch("pinecone.Pinecone") as pinecone:
            index = pinecone.return_value.Index.return_value
            index.fetch.return_value = {"vectors": {token: profile} if profile else {}}
            return builder.check_staleness("acct", tenant_id="acme")

    def test_old_profile(self) -> None:
        result = self._check({"metadata": {"last_updated": 1}})
        assert result["exists"] is True
        assert result["stale"] is True

    def test_missing_profile(self) -> None:
        result = self._check(None)
        assert result["exists"] is False
        assert result["stale"] is True
