"""The dashboard login must never work with a missing or published password."""

import unittest.mock as mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import main
from api.middleware import auth as auth_middleware
from api.routers import auth


@pytest.fixture(autouse=True)
def private_signing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth_middleware, "_CONFIGURED_KEY", "private")


def _login_status(password: str) -> int:
    app = FastAPI()
    app.include_router(auth.router)
    body = {"username": "admin", "password": password}
    return TestClient(app).post("/auth/token", json=body).status_code


@pytest.mark.parametrize("value", [None, "", "   ", "fraud-lab-2024"])
def test_unusable_password_closes_login_and_blocks_startup(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    monkeypatch.delenv("DASHBOARD_ADMIN_PASSWORD", raising=False)
    if value is not None:
        monkeypatch.setenv("DASHBOARD_ADMIN_PASSWORD", value)
    monkeypatch.setattr(auth, "_DEMO_USERS", auth._load_users())

    assert _login_status(value or "") == 401
    with (
        mock.patch.object(main, "_AUTH_ENABLED", True),
        pytest.raises(RuntimeError, match="DASHBOARD_ADMIN_PASSWORD"),
        TestClient(main.app),
    ):
        pass


def test_own_password_works(monkeypatch: pytest.MonkeyPatch) -> None:
    own = "correct horse"
    monkeypatch.setenv("DASHBOARD_ADMIN_PASSWORD", own)
    monkeypatch.setattr(auth, "_DEMO_USERS", auth._load_users())

    assert _login_status(own) == 200
    assert _login_status("fraud-lab-2024") == 401
    with (
        mock.patch.object(main, "_AUTH_ENABLED", True),
        TestClient(main.app) as client,
    ):
        assert client.get("/docs").status_code == 200


def test_no_password_needed_when_login_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "_DEMO_USERS", {})
    with (
        mock.patch.object(main, "_AUTH_ENABLED", False),
        TestClient(main.app) as client,
    ):
        assert client.get("/docs").status_code == 200
