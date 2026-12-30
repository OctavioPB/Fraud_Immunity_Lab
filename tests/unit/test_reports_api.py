"""Unit tests for the weekly report and NPS APIs."""

import unittest.mock as mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import JWTAuthMiddleware, create_access_token
from api.routers import reports
from api.schemas.immunity_score import AttackTypeCoverage
from tests.unit.fakes import fake_postgres


def _tested(attack_type: str, recall: float) -> AttackTypeCoverage:
    return AttackTypeCoverage(
        attack_type=attack_type, scenario_count=1, detection_recall=recall
    )


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.add_middleware(JWTAuthMiddleware)
    app.include_router(reports.router)
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {create_access_token('u', 'acme')}"
    return client


@pytest.fixture
def data():
    """A tenant with falling scores, one weak attack type and one untested."""
    this_week, last_week = [{"score": 60.0, "at": 2}], [{"score": 80.0, "at": 1}]
    with (
        mock.patch.object(reports, "_calculator") as calculator,
        mock.patch.object(reports, "_cost_tracker") as costs,
        mock.patch.object(reports, "_provisioner") as provisioner,
    ):
        calculator.get_score.return_value = (
            {"score": 58.0, "components": {"model_freshness": 0.5}},
            False,
        )
        calculator.get_history.side_effect = lambda _tenant, days: (
            this_week if days == 7 else last_week + this_week
        )
        calculator.build_scenario_coverage.return_value = [
            _tested("phishing", 0.95),
            _tested("card_fraud", 0.60),
            _tested("mule_account", 0.92),
            _tested("friendly_fraud", 0.99),
            AttackTypeCoverage(attack_type="smurfing", scenario_count=0),
        ]
        costs.get_monthly_spend.return_value = 90.0
        costs.get_spend_summary.return_value = {"total_usd": 10.0, "by_model": []}
        provisioner.get_tenant.return_value = {"monthly_llm_budget_usd": 100.0}
        yield mock.Mock(calculator=calculator, costs=costs, provisioner=provisioner)


class TestWeeklyReport:
    def test_content(self, client: TestClient, data: mock.Mock) -> None:
        response = client.get("/reports/acme/weekly")
        assert response.status_code == 200
        report = response.json()
        assert report["score"] == {
            "current": 58.0,
            "week_avg": 60.0,
            "prior_week_avg": 80.0,
            "delta": -20.0,
            "trend": "down",
        }
        assert report["coverage"]["gaps"] == ["smurfing"]
        assert report["coverage"]["tested_count"] == 4
        lowest = report["coverage"]["lowest_recall"]
        assert [i["attack_type"] for i in lowest] == [
            "card_fraud",
            "mule_account",
            "phishing",
        ]
        assert lowest[0]["recall"] == 0.6
        assert report["spend"]["fraction"] == 0.9

        actions = " ".join(report["recommended_actions"])
        for expected in ("smurfing", "card_fraud", "refresh", "90%", "dropped 20.0"):
            assert expected in actions

    def test_healthy_tenant(self, client: TestClient, data: mock.Mock) -> None:
        data.calculator.get_score.return_value = (
            {"score": 95.0, "components": {"model_freshness": 1.0}},
            False,
        )
        data.calculator.get_history.side_effect = lambda _tenant, days: []
        data.calculator.build_scenario_coverage.return_value = [
            _tested("phishing", 0.95)
        ]
        data.costs.get_monthly_spend.return_value = 1.0
        report = client.get("/reports/acme/weekly").json()
        assert report["score"]["trend"] == "stable"
        [action] = report["recommended_actions"]
        assert "healthy" in action

    def test_text_version(self, client: TestClient, data: mock.Mock) -> None:
        text = client.get("/reports/acme/weekly/text").json()["markdown"]
        assert "58.0 / 100  ↓ -20.0 vs. last week" in text
        assert "- Untested: smurfing" in text
        assert "`card_fraud`: 60% recall" in text
        assert "**$90.00** of $100.00 (90% of budget)" in text

    @pytest.mark.parametrize("suffix", ["", "/text"])
    def test_other_tenants_are_refused(
        self, client: TestClient, data: mock.Mock, suffix: str
    ) -> None:
        assert client.get(f"/reports/other/weekly{suffix}").status_code == 403
        data.calculator.get_score.assert_not_called()

    def test_unknown_tenant(self, client: TestClient, data: mock.Mock) -> None:
        data.provisioner.get_tenant.return_value = None
        assert client.get("/reports/acme/weekly").status_code == 404

    def test_failure_hides_the_cause(self, client: TestClient, data: mock.Mock) -> None:
        data.calculator.get_score.side_effect = RuntimeError("secret host name")
        response = client.get("/reports/acme/weekly")
        assert response.status_code == 503
        assert "secret" not in response.text


class TestNps:
    @pytest.mark.parametrize(
        ("score", "label"),
        [(10, "promoter"), (9, "promoter"), (7, "passive"), (6, "detractor")],
    )
    def test_labels_and_storage(
        self, client: TestClient, score: int, label: str
    ) -> None:
        body = {"score": score, "tenant_id": "acme", "submitted_at_ms": 5}
        with mock.patch("psycopg2.connect", return_value=fake_postgres()) as connect:
            response = client.post("/feedback/nps", json=body)
        assert response.status_code == 202
        assert response.json()["label"] == label
        execute = connect.return_value.cursor.return_value.execute
        assert execute.call_args.args[1] == ("acme", score, label, "", 5)

    def test_accepted_when_the_database_is_down(self, client: TestClient) -> None:
        body = {"score": 8, "tenant_id": "acme", "submitted_at_ms": 5}
        with mock.patch("psycopg2.connect", side_effect=OSError("down")):
            assert client.post("/feedback/nps", json=body).status_code == 202

    def test_score_range(self, client: TestClient) -> None:
        body = {"score": 11, "tenant_id": "acme", "submitted_at_ms": 5}
        assert client.post("/feedback/nps", json=body).status_code == 422
