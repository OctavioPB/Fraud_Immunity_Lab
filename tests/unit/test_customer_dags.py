"""Runs the onboarding and weekly report DAGs with a fake Airflow."""

import smtplib
import unittest.mock as mock

import pytest
from structlog.testing import capture_logs

from api.schemas.immunity_score import AttackTypeCoverage
from tests.unit.fakes import FakeAirflow

_TENANT = {
    "tenant_id": "acme-bank",
    "display_name": "Acme Bank",
    "active": True,
    "monthly_llm_budget_usd": 50.0,
}


@pytest.fixture
def tenants():
    with mock.patch("api.services.tenant_provisioner.TenantProvisioner") as cls:
        cls.return_value.get_tenant.return_value = dict(_TENANT)
        cls.return_value.list_tenants.return_value = [dict(_TENANT)]
        yield cls.return_value


@pytest.fixture
def calculator():
    with mock.patch("api.services.score_calculator.ScoreCalculator") as cls:
        calc = cls.return_value
        calc.get_score.return_value = (
            {"score": 72.0, "components": {"model_freshness": 0.9}},
            False,
        )
        calc.get_history.return_value = [{"score": 60.0}, {"score": 70.0}]
        calc.build_scenario_coverage.return_value = [
            AttackTypeCoverage(
                attack_type="phishing", scenario_count=2, detection_recall=0.9
            ),
            AttackTypeCoverage(attack_type="smurfing", scenario_count=0),
        ]
        yield calc


class TestOnboarding:
    @pytest.fixture(autouse=True)
    def dry(self, airflow: FakeAirflow) -> None:
        airflow.variables.update(
            RED_TEAM_ENABLED="true", SYNTHETIC_INJECTION_DRY_RUN="true"
        )

    def _run(self, airflow: FakeAirflow, days: int = 2):
        _, dag = airflow.load("onboarding_dag")
        return dag.run(params={"tenant_id": "acme-bank", "history_days": days})

    def test_full_run(
        self,
        airflow: FakeAirflow,
        tenants: mock.MagicMock,
        calculator: mock.MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SLACK_ONBOARDING_WEBHOOK_URL", "https://hooks.test/x")
        module, dag = airflow.load("onboarding_dag")
        with mock.patch.object(module, "post_webhook") as post:
            run = dag.run(params={"tenant_id": "acme-bank", "history_days": 2})

        assert set(run.states.values()) == {"success"}
        result = run.results["first_red_team_run"]
        assert 10 <= result["backfill_written"] <= 30  # 5-15 events a day
        assert result["backfill_errors"] == 0
        assert result["baseline_score"] == 72.0
        assert result["red_team_triggered"] is True
        calculator.invalidate_cache.assert_called_once_with("acme-bank")
        assert airflow.trigger_dag.call_args.kwargs["dag_id"] == "attack_orchestrator"
        assert airflow.variables["TENANT_ACME_BANK_ONBOARDED"] == "true"
        assert "*72.0*" in post.call_args.args[1]["text"]

    def test_kill_switch_only_skips_the_attack(
        self, airflow: FakeAirflow, tenants: mock.MagicMock, calculator: mock.MagicMock
    ) -> None:
        airflow.variables["RED_TEAM_ENABLED"] = "false"
        run = self._run(airflow)
        assert set(run.states.values()) == {"success"}
        assert run.results["first_red_team_run"]["red_team_triggered"] is False
        airflow.trigger_dag.assert_not_called()

    def test_failed_trigger_does_not_fail_onboarding(
        self, airflow: FakeAirflow, tenants: mock.MagicMock, calculator: mock.MagicMock
    ) -> None:
        airflow.trigger_dag.side_effect = RuntimeError("DAG not found")
        run = self._run(airflow)
        assert set(run.states.values()) == {"success"}
        assert run.results["first_red_team_run"]["red_team_triggered"] is False

    @pytest.mark.parametrize(
        ("record", "days", "message"),
        [
            (None, 2, "not found"),
            ({**_TENANT, "active": False}, 2, "deactivated"),
            (_TENANT, 0, "history_days"),
            (_TENANT, 366, "history_days"),
        ],
    )
    def test_invalid_request_stops_the_run(
        self,
        airflow: FakeAirflow,
        tenants: mock.MagicMock,
        record: dict | None,
        days: int,
        message: str,
    ) -> None:
        tenants.get_tenant.return_value = record
        run = self._run(airflow, days)
        assert message in str(run.errors["validate_tenant"])
        assert run.states["send_welcome_notification"] == "upstream_failed"

    def test_bootstrap_events_are_tagged_and_repeatable(
        self, airflow: FakeAirflow
    ) -> None:
        module, _ = airflow.load("onboarding_dag")
        first = module._generate_bootstrap_events("acme-bank", 3)
        again = module._generate_bootstrap_events("acme-bank", 3)
        assert all(e["metadata"]["synthetic"] is True for e in first)
        assert [e["amount"] for e in first] == [e["amount"] for e in again]

    def test_slack_failure_is_ignored(
        self, airflow: FakeAirflow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SLACK_ONBOARDING_WEBHOOK_URL", "https://hooks.test/x")
        module, _ = airflow.load("onboarding_dag")
        with mock.patch.object(module, "post_webhook", side_effect=OSError) as post:
            module._send_slack_notification(
                tenant_id="a",
                baseline_score=1.0,
                profiles=1,
                backfill=1,
                red_team_triggered=False,
            )
        post.assert_called_once()


class TestWeeklyReport:
    @pytest.fixture(autouse=True)
    def spend(self):
        with mock.patch("api.services.cost_tracker.CostTracker") as cls:
            cls.return_value.get_monthly_spend.return_value = 12.345
            yield

    @pytest.fixture
    def smtp(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("SMTP_HOST", "smtp.test")
        monkeypatch.setenv("SMTP_USERNAME", "user")
        monkeypatch.setenv("SMTP_PASSWORD", "pass")
        with mock.patch("smtplib.SMTP") as cls:
            yield cls.return_value.__enter__.return_value

    def _run(self, airflow: FakeAirflow):
        airflow.variables["WEEKLY_REPORT_SLACK_WEBHOOK"] = "https://hooks.test/x"
        _, dag = airflow.load("weekly_report_dag")
        with mock.patch("red_team.dags.shared.dag_utils.post_webhook") as post:
            run = dag.run()
        assert set(run.states.values()) == {"success"}
        return run, post.call_args.args[1]["text"]

    def test_report_is_emailed_and_summarised(
        self,
        airflow: FakeAirflow,
        tenants: mock.MagicMock,
        calculator: mock.MagicMock,
        smtp: mock.MagicMock,
    ) -> None:
        airflow.variables["TENANT_ACME_BANK_CONTACT_EMAIL"] = "ops@acme.test"
        tenants.list_tenants.return_value.append(
            {**_TENANT, "tenant_id": "gone", "active": False}
        )
        run, digest = self._run(airflow)

        [report] = run.results["generate_reports"]
        assert report["week_avg"] == 65.0
        assert report["gaps"] == ["smurfing"]
        assert report["spend_usd"] == round(12.345, 2)
        assert run.results["deliver_reports"]["emails_delivered"] == 1
        smtp.starttls.assert_called_once()
        smtp.login.assert_called_once_with("user", "pass")
        assert smtp.sendmail.call_args.args[1] == ["ops@acme.test"]
        assert "`acme-bank`" in digest
        assert "Coverage: 1/2" in digest

    @pytest.mark.parametrize(
        ("score", "arrow"), [(90.0, "↑"), (65.0, "→"), (40.0, "↓")]
    )
    def test_arrow_compares_the_score_with_the_weekly_average(
        self,
        airflow: FakeAirflow,
        tenants: mock.MagicMock,
        calculator: mock.MagicMock,
        score: float,
        arrow: str,
    ) -> None:
        calculator.get_score.return_value = ({"score": score}, False)  # average is 65
        _, digest = self._run(airflow)
        assert f"*{score:.1f}* {arrow}" in digest

    def test_failed_email_is_counted(
        self,
        airflow: FakeAirflow,
        tenants: mock.MagicMock,
        calculator: mock.MagicMock,
        smtp: mock.MagicMock,
    ) -> None:
        airflow.variables["TENANT_ACME_BANK_CONTACT_EMAIL"] = "ops@acme.test"
        smtp.sendmail.side_effect = OSError("refused")
        run, _ = self._run(airflow)
        assert run.results["deliver_reports"]["emails_failed"] == 1

    @pytest.mark.parametrize("refused", [False, True])
    def test_address_is_not_logged_or_stored(
        self,
        airflow: FakeAirflow,
        tenants: mock.MagicMock,
        calculator: mock.MagicMock,
        smtp: mock.MagicMock,
        refused: bool,
    ) -> None:
        address = "ops@acme.test"
        airflow.variables["TENANT_ACME_BANK_CONTACT_EMAIL"] = address
        if refused:
            smtp.sendmail.side_effect = smtplib.SMTPRecipientsRefused(
                {address: (550, b"unknown")}
            )
        with capture_logs() as logs:
            run, _ = self._run(airflow)
        outcome = "failed" if refused else "sent"
        assert f"weekly_report_email_{outcome}" in [entry["event"] for entry in logs]
        assert address not in str(logs)
        assert address not in str(run.results)  # Airflow stores and logs these

    def test_one_bad_tenant_does_not_block_the_others(
        self, airflow: FakeAirflow, tenants: mock.MagicMock, calculator: mock.MagicMock
    ) -> None:
        tenants.list_tenants.return_value.append({**_TENANT, "tenant_id": "other"})
        good = calculator.get_score.return_value
        calculator.get_score.side_effect = [ValueError("broken"), good]
        run, _ = self._run(airflow)
        assert [r["tenant_id"] for r in run.results["generate_reports"]] == ["other"]

    def test_email_needs_an_smtp_host(
        self, airflow: FakeAirflow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("SMTP_HOST", raising=False)
        module, _ = airflow.load("weekly_report_dag")
        assert module._send_report_email({"tenant_id": "a"}, "ops@acme.test") is False
