"""Unit tests for POST /admin/seed and /admin/reset."""

import unittest.mock as mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import JWTAuthMiddleware, create_access_token
from api.routers import admin
from api.services.score_calculator import ScoreCalculator
from tests.unit.fakes import FakeRedis, fake_postgres


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.add_middleware(JWTAuthMiddleware)
    app.include_router(admin.router)
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {create_access_token('u', 'acme')}"
    return client


@pytest.fixture
def stores():
    redis, postgres = FakeRedis(), fake_postgres()
    with (
        mock.patch.object(admin, "_redis_client", return_value=redis),
        mock.patch("psycopg2.connect", return_value=postgres) as connect,
        mock.patch("ml.graph.schema.GraphDB.get_driver"),
        mock.patch("ml.graph.schema.GraphDB.run_query") as run_query,
        mock.patch.object(admin, "_seed_alerts", return_value=["alerts"]) as alerts,
    ):
        yield mock.Mock(
            redis=redis,
            postgres=postgres,
            connect=connect,
            run_query=run_query,
            alerts=alerts,
        )


def test_login_is_required() -> None:
    app = FastAPI()
    app.add_middleware(JWTAuthMiddleware)
    app.include_router(admin.router)
    for path in ("/admin/seed", "/admin/reset"):
        assert TestClient(app).post(path).status_code == 401


class TestSeed:
    def test_seeds_every_store_for_the_callers_tenant(
        self, client: TestClient, stores: mock.Mock
    ) -> None:
        body = client.post("/admin/seed").json()
        assert body["ok"] is True
        assert body["tenant_id"] == "acme"

        # The score API reads what the seeder wrote
        coverage = ScoreCalculator(redis_client=stores.redis).build_scenario_coverage(
            "acme"
        )
        failing = {c.attack_type for c in coverage if not c.hard_rule_6_passed}
        assert failing == {"credential_stuffing", "first_party_fraud", "friendly_fraud"}
        assert all(c.scenario_count >= 1 for c in coverage)

        inserts = stores.postgres.cursor.return_value.execute.call_args_list
        assert len(inserts) == 30
        assert {c.args[1][0] for c in inserts} == {"acme"}

    def test_seeded_values_are_reported_as_demo(
        self, client: TestClient, stores: mock.Mock
    ) -> None:
        calculator = ScoreCalculator(redis_client=stores.redis)
        assert calculator.get_score("acme")[0]["demo"] is False

        client.post("/admin/seed")
        assert calculator.get_score("acme")[0]["demo"] is True
        assert calculator.get_score("other")[0]["demo"] is False
        # The seeded false-positive rate never expires, so neither may the label
        assert "demo_data:acme" not in stores.redis.ttl

        client.post("/admin/reset")
        assert calculator.get_score("acme")[0]["demo"] is False

    def test_graph_data_is_tagged_and_scoped(
        self, client: TestClient, stores: mock.Mock
    ) -> None:
        client.post("/admin/seed")
        for call in stores.run_query.call_args_list:
            _driver, query, params = call.args
            assert params["tenant_id"] == "acme"
            if "SET" in query:
                assert "synthetic" in query  # Hard Rule #3
        [rings] = [c.args[1] for c in stores.alerts.call_args_list]
        assert len(rings) == 5

    def test_unavailable_stores_are_skipped(
        self, client: TestClient, stores: mock.Mock
    ) -> None:
        stores.connect.side_effect = OSError("no database")
        stores.run_query.side_effect = OSError("no graph")
        body = client.post("/admin/seed").json()
        skipped = [s for s in body["steps"] if "skipped" in s]
        assert len(skipped) == 2

    def test_redis_failure_is_an_error(
        self, client: TestClient, stores: mock.Mock
    ) -> None:
        with mock.patch.object(admin, "_redis_client", side_effect=OSError("down")):
            body = client.post("/admin/seed").json()
        assert body["ok"] is False
        assert body["errors"] == ["Redis: down"]


class TestReset:
    def test_only_the_callers_data_is_removed(
        self, client: TestClient, stores: mock.Mock
    ) -> None:
        stores.redis.data = {
            "immunity_score:acme": "1",
            "detection_recall:acme:phishing": "0.9",
            "detection_recall:other:phishing": "0.9",
            "immunity_score:acme-two": "1",
        }
        body = client.post("/admin/reset").json()
        assert body["ok"] is True
        assert set(stores.redis.data) == {
            "detection_recall:other:phishing",
            "immunity_score:acme-two",
        }
        assert stores.run_query.call_args.args[2] == {"tenant_id": "acme"}
        deletes = stores.postgres.cursor.return_value.execute.call_args_list
        assert [d.args[1] for d in deletes] == [("acme",), ("acme",)]
        assert "scenario_runs" in deletes[1].args[0]

    def test_unavailable_stores(self, client: TestClient, stores: mock.Mock) -> None:
        stores.connect.side_effect = OSError("no database")
        stores.run_query.side_effect = OSError("no graph")
        with mock.patch.object(admin, "_redis_client", side_effect=OSError("down")):
            body = client.post("/admin/reset").json()
        assert body["errors"] == ["Redis: down"]
        assert len([s for s in body["steps"] if "skipped" in s]) == 2
