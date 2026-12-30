"""Unit tests for LLM cost tracking and the Prometheus endpoint."""

import types
import unittest.mock as mock
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import metrics
from api.services.cost_tracker import CostTracker, estimate_cost_usd
from tests.unit.fakes import fake_postgres


def _database(rows: list | None = None):
    return mock.patch("psycopg2.connect", return_value=fake_postgres(rows))


def _query_params(connect: mock.MagicMock) -> tuple:
    return connect.return_value.cursor.return_value.execute.call_args.args[1]


class TestCostTracker:
    def test_estimate(self) -> None:
        assert estimate_cost_usd("gpt-4o", 1000, 1000) == 0.02
        assert estimate_cost_usd("unknown-model", 1000, 1000) == 0.04

    def test_call_is_stored(self) -> None:
        with _database() as connect:
            cost = CostTracker().log_cost("acme", "gpt-4o", 1000, 1000, dag_run_id="r")
        assert cost == 0.02
        assert _query_params(connect)[:6] == ("acme", "gpt-4o", 1000, 1000, 0.02, "r")
        connect.return_value.commit.assert_called_once()

    def test_database_down_does_not_block_the_caller(self) -> None:
        with mock.patch("psycopg2.connect", side_effect=OSError("down")):
            tracker = CostTracker()
            assert tracker.log_cost("acme", "gpt-4o", 1000) == 0.005
            assert tracker.get_monthly_spend("acme") == 0.0
            assert tracker.get_spend_summary("acme")["by_model"] == []

    def test_month_starts_at_midnight_utc(self) -> None:
        with _database([(12.5,)]) as connect:
            assert CostTracker().get_monthly_spend("acme") == 12.5
        start = datetime.fromtimestamp(_query_params(connect)[1] / 1000, tz=UTC)
        now = datetime.now(tz=UTC)
        assert start == datetime(now.year, now.month, 1, tzinfo=UTC)

    @pytest.mark.parametrize(
        ("spend", "budget", "alert"),
        [(79.0, 100.0, False), (80.0, 100.0, True), (5.0, 0.0, False)],
    )
    def test_budget_alert(self, spend: float, budget: float, alert: bool) -> None:
        with _database([(spend,)]):
            assert CostTracker().check_budget_alert("acme", budget) is alert

    def test_summary(self) -> None:
        rows = [("gpt-4o", 10, 20, 1.5, 3), ("gpt-4o-mini", 1, 2, 0.25, 1)]
        with _database(rows):
            summary = CostTracker().get_spend_summary("acme", days=7)
        assert summary["total_usd"] == 1.75
        assert summary["by_model"][0] == {
            "model": "gpt-4o",
            "prompt_tokens": 10,
            "completion_tokens": 20,
            "cost_usd": 1.5,
            "call_count": 3,
        }


class TestMetrics:
    @pytest.fixture
    def client(self) -> TestClient:
        app = FastAPI()
        app.include_router(metrics.router)
        return TestClient(app)

    @pytest.fixture
    def broker(self):
        """`transactions` has two partitions, 1,500 and 10 messages long."""
        topic = types.SimpleNamespace(partitions={0: None, 1: None})
        high = {0: 1500, 1: 10}
        with (
            mock.patch("confluent_kafka.admin.AdminClient") as admin,
            mock.patch("confluent_kafka.Consumer") as consumer,
        ):
            admin.return_value.list_topics.return_value.topics = {"transactions": topic}
            consumer.return_value.get_watermark_offsets.side_effect = (
                lambda tp, timeout: (0, high[tp.partition])
            )

            def committed(partitions: list, timeout: float) -> list:
                for tp in partitions:
                    # Partition 1 has no committed offset, which Kafka reports as -1001
                    tp.offset = 100 if tp.partition == 0 else -1001
                return partitions

            consumer.return_value.committed.side_effect = committed
            yield

    def test_lag_and_budget(self, client: TestClient, broker: None) -> None:
        tenants = [
            {"tenant_id": "lag-a", "active": True, "monthly_llm_budget_usd": 100.0},
            {"tenant_id": "lag-b", "active": False, "monthly_llm_budget_usd": 100.0},
            {"tenant_id": "lag-c", "active": True, "monthly_llm_budget_usd": 0.0},
        ]
        with (
            mock.patch.object(metrics, "_provisioner") as provisioner,
            mock.patch.object(metrics, "_cost_tracker") as tracker,
        ):
            provisioner.list_tenants.return_value = tenants
            tracker.get_monthly_spend.return_value = 25.0
            text = client.get("/metrics").text

        lag = 'fil_consumer_lag_messages{partition="%s",topic="transactions"} %s'
        assert lag % (0, 1400.0) in text
        assert lag % (1, 10.0) in text
        assert 'fil_consumer_lag_alert{topic="transactions"} 1.0' in text
        assert 'fil_consumer_lag_alert{topic="logins"} 0.0' in text
        assert 'fil_llm_budget_fraction{tenant_id="lag-a"} 0.25' in text
        assert "lag-b" not in text
        assert "lag-c" not in text

    def test_no_topics_yet(self, broker: None) -> None:
        with mock.patch("confluent_kafka.admin.AdminClient") as admin:
            admin.return_value.list_topics.return_value.topics = {}
            assert metrics._get_consumer_lag() == {}

    def test_still_answers_when_services_are_down(self, client: TestClient) -> None:
        with (
            mock.patch("confluent_kafka.admin.AdminClient", side_effect=OSError),
            mock.patch.object(metrics, "_provisioner") as provisioner,
        ):
            provisioner.list_tenants.side_effect = OSError("down")
            assert client.get("/metrics").status_code == 200
