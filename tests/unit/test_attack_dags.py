"""Runs attack_orchestrator and scenario_generator with a fake Airflow."""

import json
import shutil
import unittest.mock as mock
from pathlib import Path

import pytest

from ingestion.schemas.registry import deserialize, load_schema
from red_team.scenarios.schema import load_scenario
from tests.unit.fakes import FailError, FakeAirflow, FakeKafka, FakeRedis, fake_postgres

_TX = load_schema("transaction_event")

_SCENARIO = {
    "attack_type": "phishing",
    "complexity": "high",
    "target_segment": "retail_banking",
    "evasion_tactics": ["vpn"],
    "transaction_pattern": {"note": "small amounts", "contact": "victim@bank.com"},
    "expected_detection_signals": ["drift"],
}


@pytest.fixture(autouse=True)
def red_team_on(airflow: FakeAirflow, red_team_enabled: None) -> None:
    airflow.variables["RED_TEAM_ENABLED"] = "true"


@pytest.fixture
def openai_cls():
    """A live agent's OpenAI client, returning _SCENARIO."""
    with (
        mock.patch("openai.OpenAI") as cls,
        mock.patch("red_team.agents.base_agent.time.sleep"),
    ):
        response = cls.return_value.chat.completions.create.return_value
        response.choices[0].message.content = json.dumps(_SCENARIO)
        response.usage.prompt_tokens = 1000
        response.usage.completion_tokens = 1000
        yield cls


@pytest.fixture
def kafka():
    """One fake broker for the events and the audit records."""
    broker = FakeKafka()
    producer = "ingestion.producers.synthetic_producer"
    with (
        mock.patch(f"{producer}.Producer", return_value=broker),
        mock.patch("confluent_kafka.Producer", return_value=broker),
        mock.patch(f"{producer}.SchemaRegistry") as registry,
    ):
        registry.return_value.register.return_value = 1
        yield broker


@pytest.fixture
def evaluate():
    """A detector that flags every transaction."""
    target = "ml.anomaly.anomaly_pipeline.run_detection_pipeline"
    with mock.patch(target, return_value={"flagged": True}) as fn:
        yield fn


@pytest.fixture
def results():
    """PostgreSQL, with fixed 30-day totals, and Redis."""
    postgres, redis = fake_postgres([(3, 4, 2, 1, 4)]), FakeRedis()
    with (
        mock.patch("psycopg2.connect", return_value=postgres),
        mock.patch("redis.from_url", return_value=redis),
    ):
        yield mock.Mock(postgres=postgres, redis=redis)


def _audit_records(kafka: FakeKafka) -> list[dict]:
    return [json.loads(v) for t, v in kafka.sent if t == "synthetic_audit"]


class TestAttackOrchestrator:
    def test_kill_switch_skips_every_task(self, airflow: FakeAirflow) -> None:
        airflow.variables["RED_TEAM_ENABLED"] = "false"
        _, dag = airflow.load("attack_orchestrator")
        run = dag.run()
        assert set(run.states.values()) == {"skipped"}
        assert len(run.states) == 8

    def test_live_run(
        self,
        airflow: FakeAirflow,
        openai_cls: mock.MagicMock,
        kafka: FakeKafka,
        evaluate: mock.MagicMock,
        results: mock.Mock,
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "false"
        _, dag = airflow.load("attack_orchestrator")
        run = dag.run(conf={"scenario_yaml": "07_phishing_spear.yaml"})

        assert set(run.states.values()) == {"success"}
        assert run.results["inject_to_kafka"]["total_events"] == 8
        assert kafka.topics().count("transactions") == 3
        agent, orchestrator = _audit_records(kafka)
        assert agent["scenario_id"] == orchestrator["scenario_id"]
        assert agent["cost_usd"] > 0
        assert orchestrator["dag_run_id"] == "test-run"
        for record in (agent, orchestrator):
            assert record["dry_run"] is False
            assert record["pii_detected"] is True
        assert "victim@bank.com" not in json.dumps(run.results)

        # The detector was tested on the injected transactions, without their label
        sent = [deserialize(v, _TX) for t, v in kafka.sent if t == "transactions"]
        calls = [call.args[0] for call in evaluate.call_args_list]
        tested, normal = calls[: len(sent)], calls[len(sent) :]
        for field in ("transaction_id", "amount", "channel", "merchant_id"):
            assert [t[field] for t in tested] == [s[field] for s in sent]
        for event in sent:
            assert event["account_id"] not in json.dumps(run.results)
            assert event["metadata"]["attack_type"] == "phishing"
        assert "phishing" not in str(evaluate.call_args_list)
        assert tested[0]["metadata"] == {"synthetic": "true", "origin": "red_team"}

        # The same accounts also made ordinary payments, which are not published
        assert {n["account_id"] for n in normal} == {t["account_id"] for t in tested}
        assert not {n["transaction_id"] for n in normal} & {
            s["transaction_id"] for s in sent
        }

        assert run.results["record_results"] == {
            "score_updated": True,
            "recall_30d": 0.75,
            "transactions_30d": 4,
            "runs_30d": 2,
            "false_alarm_rate_30d": 0.25,
        }
        assert results.redis.data["fp_rate:default"] == "0.25"
        assert results.redis.data["detection_recall:default:phishing"] == "0.75"
        assert results.redis.data["scenario_count_30d:default:phishing"] == "2"

    def test_results_belong_to_the_tenant_of_the_run(
        self,
        airflow: FakeAirflow,
        openai_cls: mock.MagicMock,
        kafka: FakeKafka,
        evaluate: mock.MagicMock,
        results: mock.Mock,
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "false"
        _, dag = airflow.load("attack_orchestrator")
        dag.run(conf={"scenario_yaml": "06_smurfing.yaml", "tenant_id": "acme"})
        assert evaluate.call_args.kwargs["tenant_id"] == "acme"
        # The agent called it phishing; the scenario file decides
        assert "detection_recall:acme:smurfing" in results.redis.data
        assert not [key for key in results.redis.data if "default" in key]

    def test_missing_token_secret_stops_the_run_before_anything_is_sent(
        self,
        airflow: FakeAirflow,
        openai_cls: mock.MagicMock,
        kafka: FakeKafka,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "false"
        monkeypatch.delenv("PII_TOKEN_SECRET")
        _, dag = airflow.load("attack_orchestrator")
        run = dag.run()
        assert "PII_TOKEN_SECRET" in str(run.errors["inject_to_kafka"])
        assert "transactions" not in kafka.topics()

    def test_dry_run_sends_and_pays_nothing(
        self,
        airflow: FakeAirflow,
        openai_cls: mock.MagicMock,
        kafka: FakeKafka,
        evaluate: mock.MagicMock,
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "true"
        _, dag = airflow.load("attack_orchestrator")
        run = dag.run()

        assert set(run.states.values()) == {"success"}
        assert run.results["trigger_detection_eval"]["eval_status"] == (
            "skipped_dry_run"
        )
        openai_cls.assert_not_called()
        evaluate.assert_not_called()
        assert kafka.sent == []
        assert run.results["record_results"]["score_updated"] is False

    def test_placeholder_is_not_sent_if_the_setting_changes_mid_run(
        self, airflow: FakeAirflow, kafka: FakeKafka
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "true"
        _, dag = airflow.load("attack_orchestrator")
        validate = next(c for c in dag.calls if c.task_id == "validate_output")
        original = validate.fn

        def go_live(result: dict) -> dict:
            airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "false"
            return original(result)

        validate.fn = go_live
        run = dag.run()
        assert run.results["inject_to_kafka"]["dry_run"] is True
        assert kafka.sent == []

    def test_partial_send_is_audited_and_not_retried(
        self, airflow: FakeAirflow, openai_cls: mock.MagicMock, kafka: FakeKafka
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "false"
        kafka.rejected = {"logins"}
        _, dag = airflow.load("attack_orchestrator")
        run = dag.run(conf={"scenario_yaml": "07_phishing_spear.yaml"})

        assert isinstance(run.errors["inject_to_kafka"], FailError)
        assert run.states["log_to_audit"] == "upstream_failed"
        assert _audit_records(kafka)[-1]["agent_class"] == "attack_orchestrator"
        assert len(_audit_records(kafka)) == 2

    def test_nothing_sent_can_be_retried(
        self, airflow: FakeAirflow, openai_cls: mock.MagicMock, kafka: FakeKafka
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "false"
        kafka.rejected = {"transactions", "logins", "devices"}
        _, dag = airflow.load("attack_orchestrator")
        run = dag.run()

        assert run.states["inject_to_kafka"] == "failed"
        assert not isinstance(run.errors["inject_to_kafka"], FailError)
        assert len(_audit_records(kafka)) == 1  # the agent's own

    def test_scenario_can_be_pinned(self, airflow: FakeAirflow) -> None:
        _, dag = airflow.load("attack_orchestrator")
        run = dag.run(conf={"scenario_yaml": "06_smurfing.yaml"})
        assert run.results["select_scenario"] == "06_smurfing.yaml"
        assert run.results["inject_to_kafka"]["attack_type"] == "smurfing"

    def test_unknown_pinned_scenario_fails(self, airflow: FakeAirflow) -> None:
        _, dag = airflow.load("attack_orchestrator")
        run = dag.run(conf={"scenario_yaml": "missing.yaml"})
        assert isinstance(run.errors["select_scenario"], FileNotFoundError)
        assert run.states["inject_to_kafka"] == "upstream_failed"

    def test_empty_library_fails(self, airflow: FakeAirflow, tmp_path: Path) -> None:
        module, dag = airflow.load("attack_orchestrator")
        with mock.patch.object(module, "_SCENARIOS_DIR", tmp_path):
            run = dag.run()
        assert "No scenario YAML" in str(run.errors["select_scenario"])

    def test_detector_outage_is_saved_but_does_not_change_the_score(
        self,
        airflow: FakeAirflow,
        openai_cls: mock.MagicMock,
        kafka: FakeKafka,
        evaluate: mock.MagicMock,
        results: mock.Mock,
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "false"
        evaluate.side_effect = ConnectionError("no Pinecone")
        _, dag = airflow.load("attack_orchestrator")
        run = dag.run()
        assert run.results["trigger_detection_eval"]["eval_status"] == "no_answer"
        assert run.results["record_results"]["score_updated"] is False
        statements = str(results.postgres.cursor.return_value.execute.call_args_list)
        assert "INSERT INTO scenario_runs" in statements
        assert results.redis.data == {}


class TestScenarioGenerator:
    @pytest.fixture
    def library(self, airflow: FakeAirflow, tmp_path: Path):
        module, dag = airflow.load("scenario_generator")
        shutil.copy(module._SCENARIOS_DIR / "06_smurfing.yaml", tmp_path)
        with mock.patch.object(module, "_SCENARIOS_DIR", tmp_path):
            yield dag, tmp_path

    def test_writes_valid_scenarios(
        self, airflow: FakeAirflow, library, openai_cls: mock.MagicMock
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "false"
        dag, directory = library
        with mock.patch("red_team.agents.base_agent.AuditProducer"):
            run = dag.run()

        assert run.results["audit_library"]["type_counts"] == {"smurfing": 1}
        written = run.results["write_new_configs"]
        assert len(written) == 6  # two for each of three agents
        for name in written:
            assert load_scenario(directory / name).attack_type == "phishing"
        assert run.results["report_coverage"] == {
            "total": 7,
            "by_type": {"smurfing": 1, "phishing": 6},
            "gaps": ["smurfing"],
        }

    def test_dry_run_writes_nothing(
        self, airflow: FakeAirflow, library, openai_cls: mock.MagicMock
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "true"
        dag, directory = library
        run = dag.run()
        assert len(run.results["generate_variants"]) == 6
        assert run.results["write_new_configs"] == []
        assert len(list(directory.iterdir())) == 1
        openai_cls.assert_not_called()

    def test_failed_generation_does_not_stop_the_run(
        self, airflow: FakeAirflow, library, openai_cls: mock.MagicMock
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "false"
        openai_cls.return_value.chat.completions.create.side_effect = OSError("down")
        dag, _ = library
        with mock.patch("red_team.agents.base_agent.AuditProducer"):
            run = dag.run()
        assert run.results["generate_variants"] == []
        assert run.states["report_coverage"] == "success"

    def test_kill_switch(self, airflow: FakeAirflow, library) -> None:
        airflow.variables["RED_TEAM_ENABLED"] = "false"
        dag, _ = library
        assert set(dag.run().states.values()) == {"skipped"}
