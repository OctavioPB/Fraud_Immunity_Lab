"""Unit tests for GET /fraud-rings, with Neo4j replaced by a fake driver."""

import unittest.mock as mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import JWTAuthMiddleware
from api.routers.fraud_rings import get_graph_driver, router

_ROW = {
    "ring_id": "ring-1",
    "risk_score": 0.7,
    "signals": ["unidirectional_flow"],
    "synthetic": True,
    "detected_at": 1_700_000_000_000,
    "member_ids": ["tok_a", "tok_b", "tok_c"],
}


@pytest.fixture
def driver() -> mock.MagicMock:
    return mock.MagicMock()


@pytest.fixture
def client(driver: mock.MagicMock) -> TestClient:
    app = FastAPI()
    app.add_middleware(JWTAuthMiddleware, enforce=False)
    app.include_router(router)
    app.dependency_overrides[get_graph_driver] = lambda: driver
    return TestClient(app)


def _session(driver: mock.MagicMock) -> mock.MagicMock:
    return driver.session.return_value.__enter__.return_value


def test_returns_stored_rings_for_the_callers_tenant(
    client: TestClient, driver: mock.MagicMock
) -> None:
    _session(driver).run.return_value = [_ROW]

    response = client.get("/fraud-rings?limit=5")

    assert response.status_code == 200
    ring = response.json()["rings"][0]
    assert ring["ring_id"] == "ring-1"
    assert ring["detected_at_ms"] == _ROW["detected_at"]
    parameters = _session(driver).run.call_args.args[1]
    assert parameters["tenant_id"] == "default"
    assert parameters["limit"] == 5


def test_no_rings_is_an_empty_list(client: TestClient, driver: mock.MagicMock) -> None:
    _session(driver).run.return_value = []
    assert client.get("/fraud-rings").json()["rings"] == []


def test_database_failure_is_an_error_not_sample_data(
    client: TestClient, driver: mock.MagicMock
) -> None:
    driver.session.side_effect = RuntimeError("bolt://secret-host refused")

    response = client.get("/fraud-rings")

    assert response.status_code == 503
    assert response.json() == {"detail": "Fraud ring data is unavailable"}
