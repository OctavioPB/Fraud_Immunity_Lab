"""Shared pytest fixtures for all test suites."""

import os
import socket

# C clients (Kafka, PostgreSQL) bypass the socket guard below, so point them at a
# closed local port. Must run before application modules read the environment.
if not os.getenv("FIL_INTEGRATION"):
    os.environ["KAFKA_BOOTSTRAP_SERVERS"] = "127.0.0.1:1"
    os.environ["DATABASE_URL"] = "postgresql://test:test@127.0.0.1:1/test"

import pytest


class NetworkBlockedError(OSError):
    """Raised when a unit test tries to open a network connection."""


@pytest.fixture(autouse=True)
def block_network(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unit tests must not reach OpenAI, Redis or any other service."""
    if request.node.get_closest_marker("integration"):
        return

    real_connect = socket.socket.connect
    real_socketpair = socket.socketpair
    in_socketpair = False

    def guarded_connect(self, address):  # type: ignore[no-untyped-def]
        if in_socketpair:
            return real_connect(self, address)
        raise NetworkBlockedError(f"Network blocked in unit tests: {address}")

    def guarded_socketpair(*args, **kwargs):  # type: ignore[no-untyped-def]
        # asyncio needs a socketpair, which Windows builds with a local connect
        nonlocal in_socketpair
        in_socketpair = True
        try:
            return real_socketpair(*args, **kwargs)
        finally:
            in_socketpair = False

    def blocked_dns(host, *args, **kwargs):  # type: ignore[no-untyped-def]
        raise NetworkBlockedError(f"DNS blocked in unit tests: {host}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "socketpair", guarded_socketpair)
    monkeypatch.setattr(socket, "getaddrinfo", blocked_dns)


@pytest.fixture(autouse=True)
def disable_red_team_in_unit_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Unit tests must not trigger real LLM calls or inject into Kafka.
    Override env flags so the kill-switch is active by default.
    """
    monkeypatch.setenv("RED_TEAM_ENABLED", "false")
    monkeypatch.setenv("SYNTHETIC_INJECTION_DRY_RUN", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")
    monkeypatch.setenv("PII_TOKEN_SECRET", "unit-test-value")


@pytest.fixture
def red_team_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enable red-team for tests that specifically need to exercise agent logic."""
    monkeypatch.setenv("RED_TEAM_ENABLED", "true")


@pytest.fixture
def airflow(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """A minimal Airflow, so DAG files can be imported and run."""
    from tests.unit.fakes import FakeAirflow

    return FakeAirflow(monkeypatch)
