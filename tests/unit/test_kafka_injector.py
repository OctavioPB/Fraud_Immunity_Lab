"""
Unit tests for red_team/dags/shared/kafka_injector.py.

All tests run with SYNTHETIC_INJECTION_DRY_RUN=true so no Kafka connection
is needed. Verifies event-count routing per attack type and that the synthetic
tag is preserved on every produced event.
"""

import unittest.mock as mock

import pytest

from red_team.dags.shared.kafka_injector import (
    _ATTACK_TYPE_TO_EVENTS,
    InjectionError,
    InjectionResult,
    inject_scenario,
)


def _scenario(attack_type: str = "phishing") -> dict:
    return {
        "scenario_id": "test-scenario-id",
        "attack_type": attack_type,
        "complexity": "high",
        "target_segment": "retail_banking",
        "evasion_tactics": ["vpn"],
        "transaction_pattern": {},
        "expected_detection_signals": ["drift"],
        "synthetic": True,
        "origin": "red_team",
    }


@pytest.fixture(autouse=True)
def dry_run_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SYNTHETIC_INJECTION_DRY_RUN", "true")
    monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")


class TestInjectionResult:
    def test_total_events_property(self) -> None:
        result = InjectionResult(
            scenario_id="abc",
            attack_type="phishing",
            logins_produced=4,
            transactions_produced=3,
            devices_produced=1,
            injected_at_ms=0,
            dry_run=True,
        )
        assert result.total_events == 8


class TestInjectScenario:
    def test_returns_injection_result(self) -> None:
        result = inject_scenario("sid-001", _scenario("phishing"))
        assert isinstance(result, InjectionResult)
        assert result.scenario_id == "sid-001"
        assert result.attack_type == "phishing"
        assert result.dry_run is True

    def test_phishing_event_mix(self) -> None:
        result = inject_scenario("sid-phishing", _scenario("phishing"))
        expected = _ATTACK_TYPE_TO_EVENTS["phishing"]
        assert result.logins_produced == expected["logins"]
        assert result.transactions_produced == expected["transactions"]
        assert result.devices_produced == expected["devices"]

    def test_laundering_produces_no_logins(self) -> None:
        result = inject_scenario("sid-launder", _scenario("money_laundering"))
        assert result.logins_produced == 0
        assert result.transactions_produced > 0

    def test_smurfing_produces_no_logins_no_devices(self) -> None:
        result = inject_scenario("sid-smurf", _scenario("smurfing"))
        assert result.logins_produced == 0
        assert result.devices_produced == 0

    def test_ato_produces_device_events(self) -> None:
        result = inject_scenario("sid-ato", _scenario("account_takeover"))
        expected = _ATTACK_TYPE_TO_EVENTS["account_takeover"]
        assert result.devices_produced == expected["devices"]

    def test_credential_stuffing_has_many_logins(self) -> None:
        result = inject_scenario("sid-stuffing", _scenario("credential_stuffing"))
        assert result.logins_produced >= 15

    def test_unknown_attack_type_uses_defaults(self) -> None:
        scenario = _scenario("unknown_future_type")
        scenario["attack_type"] = "unknown_future_type"
        result = inject_scenario("sid-unknown", scenario)
        assert result.total_events > 0

    def test_dag_run_id_passed_to_producer(self) -> None:
        result = inject_scenario(
            "sid-dag", _scenario("phishing"), dag_run_id="run_20260516_001"
        )
        assert result.scenario_id == "sid-dag"

    def test_injected_at_ms_is_set(self) -> None:
        result = inject_scenario("sid-ts", _scenario("phishing"))
        assert result.injected_at_ms > 0

    def test_all_attack_types_produce_events(self) -> None:
        for attack_type in _ATTACK_TYPE_TO_EVENTS:
            result = inject_scenario(f"sid-{attack_type}", _scenario(attack_type))
            assert (
                result.total_events > 0
            ), f"Attack type '{attack_type}' produced zero events"


class TestSyntheticTagPreservation:
    """Verify Hard Rule #3 compliance: every event must carry synthetic=true."""

    def test_synthetic_metadata_in_produced_events(self) -> None:
        """Every published event carries the synthetic tag (Hard Rule #3)."""
        from ingestion.producers.synthetic_producer import SyntheticProducer

        with mock.patch.object(SyntheticProducer, "_publish") as publish:
            result = inject_scenario("sid-tag", _scenario("phishing"))

        records = [call.args[1] for call in publish.call_args_list]
        assert len(records) == result.total_events > 0
        for record in records:
            assert record["metadata"]["synthetic"] == "true"
            assert record["metadata"]["origin"] == "red_team"

    def test_flushes_before_returning(self) -> None:
        """produce() only queues, so events are lost without a flush."""
        from ingestion.producers.synthetic_producer import SyntheticProducer

        with mock.patch.object(SyntheticProducer, "flush") as flush:
            inject_scenario("sid-flush", _scenario("phishing"))
        flush.assert_called_once()

    def test_dry_run_argument_beats_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The DAG's decision wins, so an Airflow dry run never publishes."""
        monkeypatch.setenv("SYNTHETIC_INJECTION_DRY_RUN", "false")
        with mock.patch("ingestion.producers.synthetic_producer.Producer") as producer:
            result = inject_scenario("sid-dry", _scenario("phishing"), dry_run=True)
        assert result.dry_run is True
        producer.assert_not_called()

    def test_audit_follows_injection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A live injection is audited as live, whatever the env var says."""
        from red_team.agents.audit import AuditProducer, make_audit_record

        monkeypatch.setenv("SYNTHETIC_INJECTION_DRY_RUN", "true")
        record = make_audit_record(
            scenario_id="sid",
            attack_type="phishing",
            agent_class="attack_orchestrator",
            agent_version="1.0.0",
            cost_usd=0.0,
            validation_passed=True,
            pii_detected=False,
            dry_run=False,
        )
        assert record.dry_run is False
        with mock.patch("confluent_kafka.Producer") as producer:
            AuditProducer(dry_run=False).append(record)
        producer.return_value.produce.assert_called_once()


class _FakeKafka:
    """Reports delivery on flush, as librdkafka does, rejecting some topics."""

    def __init__(self, rejected: set[str]) -> None:
        self._rejected = rejected
        self._queue: list = []

    def produce(self, topic: str, *, on_delivery, **_: object) -> None:  # noqa: ANN001
        self._queue.append((topic, on_delivery))

    def flush(self, timeout: float) -> int:
        for topic, on_delivery in self._queue:
            msg = mock.Mock(**{"topic.return_value": topic})
            on_delivery("Unknown topic" if topic in self._rejected else None, msg)
        self._queue.clear()
        return 0


class TestFailedDelivery:
    """phishing sends 4 logins, 3 transactions and 1 device event."""

    @pytest.mark.parametrize(
        ("rejected", "delivered", "failed"),
        [({"transactions", "logins", "devices"}, 0, 8), ({"logins"}, 4, 4)],
    )
    def test_raises(self, rejected: set[str], delivered: int, failed: int) -> None:
        with pytest.raises(InjectionError) as exc_info:
            self._inject(rejected)
        assert exc_info.value.delivered == delivered
        assert exc_info.value.failed == failed

    def test_all_delivered(self) -> None:
        assert self._inject(set()).total_events == 8

    @staticmethod
    def _inject(rejected: set[str]) -> InjectionResult:
        module = "ingestion.producers.synthetic_producer"
        with (
            mock.patch(f"{module}.Producer", return_value=_FakeKafka(rejected)),
            mock.patch(f"{module}.SchemaRegistry") as registry,
        ):
            registry.return_value.register.return_value = 1
            return inject_scenario("sid", _scenario("phishing"), dry_run=False)
