"""Runs attack_orchestrator and scenario_generator with a fake Airflow."""

import json
import shutil
import unittest.mock as mock
from pathlib import Path

import pytest

from red_team.scenarios.schema import load_scenario
from tests.unit.fakes import FailError, FakeAirflow, FakeKafka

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
    with mock.patch("ml.anomaly.anomaly_pipeline.run_scenario_detection_eval") as fn:
        fn.return_value = {"recall": 0.95, "hard_rule_6_passed": True}
        yield fn


def _audit_records(kafka: FakeKafka) -> list[dict]:
    return [json.loads(v) for t, v in kafka.sent if t == "synthetic_audit"]


class TestAttackOrchestrator:
    def test_kill_switch_skips_every_task(self, airflow: FakeAirflow) -> None:
        airflow.variables["RED_TEAM_ENABLED"] = "false"
        _, dag = airflow.load("attack_orchestrator")
        run = dag.run()
        assert set(run.states.values()) == {"skipped"}
        assert len(run.states) == 7

    def test_live_run(
        self,
        airflow: FakeAirflow,
        openai_cls: mock.MagicMock,
        kafka: FakeKafka,
        evaluate: mock.MagicMock,
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "false"
        _, dag = airflow.load("attack_orchestrator")
        run = dag.run()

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
        evaluate.assert_called_once()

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
        run = dag.run()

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
        assert run.results["inject_to_kafka"]["attack_type"] == "money_laundering"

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

    def test_failed_evaluation_does_not_fail_the_run(
        self,
        airflow: FakeAirflow,
        openai_cls: mock.MagicMock,
        kafka: FakeKafka,
        evaluate: mock.MagicMock,
    ) -> None:
        airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "false"
        evaluate.side_effect = ConnectionError("no Pinecone")
        _, dag = airflow.load("attack_orchestrator")
        result = dag.run().results["trigger_detection_eval"]
        assert result["eval_status"] == "unavailable"
        assert "no Pinecone" in result["error"]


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
