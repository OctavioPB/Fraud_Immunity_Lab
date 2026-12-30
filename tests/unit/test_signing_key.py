"""Login tokens must never be signed with a missing or published key."""

import importlib.util
import unittest.mock as mock
from collections.abc import Iterator
from types import ModuleType

import jwt
import pytest
from fastapi.testclient import TestClient

from api import main
from api.middleware import auth
from api.routers import auth as auth_router

PUBLISHED = sorted(auth._PUBLISHED_KEYS)


@pytest.fixture
def load(monkeypatch: pytest.MonkeyPatch) -> Iterator:
    """Load a separate copy of the module, as a new process with this key would."""

    def _load(key: str | None) -> ModuleType:
        monkeypatch.delenv("API_SECRET_KEY", raising=False)
        if key is not None:
            monkeypatch.setenv("API_SECRET_KEY", key)
        spec = importlib.util.find_spec("api.middleware.auth")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    return _load


@pytest.mark.parametrize("key", [None, "", "  ", *PUBLISHED])
def test_unusable_key_is_refused_and_cannot_forge(load, key: str | None) -> None:
    module = load(key)
    with pytest.raises(RuntimeError, match="API_SECRET_KEY"):
        module.require_signing_key()

    claims = jwt.decode(
        module.create_access_token("admin", "default"),
        options={"verify_signature": False},
    )
    for known in filter(None, [key, *PUBLISHED]):
        forged = jwt.encode(claims, known, algorithm="HS256")
        with pytest.raises(jwt.InvalidSignatureError):
            module._decode_token(forged)


def test_private_key_is_used(load) -> None:
    private = "p" * 64
    module = load(private)
    module.require_signing_key()
    token = module.create_access_token("admin", "default")
    assert jwt.decode(token, private, algorithms=["HS256"])["sub"] == "admin"


@pytest.mark.parametrize("auth_enabled", [True, False])
def test_startup_needs_a_key_only_with_login_on(
    monkeypatch: pytest.MonkeyPatch, auth_enabled: bool
) -> None:
    monkeypatch.setattr(auth, "_CONFIGURED_KEY", None)
    monkeypatch.setattr(auth_router, "_DEMO_USERS", {"admin": "own"})
    client = TestClient(main.app)
    with mock.patch.object(main, "_AUTH_ENABLED", auth_enabled):
        if auth_enabled:
            with pytest.raises(RuntimeError, match="API_SECRET_KEY"):
                client.__enter__()
        else:
            with client:
                assert client.get("/docs").status_code == 200
