"""Unit tests for the alert feed: forwarding, tickets and tenant separation."""

import json
import unittest.mock as mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from starlette.websockets import WebSocketDisconnect

from api.middleware.auth import JWTAuthMiddleware, create_access_token
from api.routers import alerts
from ingestion.consumers.alert_consumer import AlertConsumer, severity

_ALERT = {
    "alert_type": "fraud_ring_detected",
    "tenant_id": "acme",
    "ring_id": "ring-1",
    "risk_score": 0.9,
    "member_count": 4,
    "signals": ["shared_ip"],
    "synthetic": True,
    "detected_at_ms": 1_700_000_000_000,
}


# ── Kafka → Redis ──────────────────────────────────────────────────────────────


@pytest.fixture
def consumer() -> AlertConsumer:
    with (
        mock.patch("ingestion.consumers.base_consumer.Consumer"),
        mock.patch("ingestion.consumers.base_consumer.Producer"),
        mock.patch("ingestion.consumers.alert_consumer.redis.from_url"),
    ):
        return AlertConsumer()


def test_alert_is_stored_for_its_own_tenant(consumer: AlertConsumer) -> None:
    consumer.process(consumer.deserialize(json.dumps(_ALERT).encode()))

    key, fields = consumer._redis.xadd.call_args.args
    event = json.loads(fields["data"])
    assert key == "alerts:acme"
    assert event["synthetic"] is True
    assert event["severity"] == "high"
    assert event["member_count"] == 4


@pytest.mark.parametrize("missing", ["tenant_id", "synthetic"])
def test_alert_without_tenant_or_tag_is_rejected(
    consumer: AlertConsumer, missing: str
) -> None:
    event = {k: v for k, v in _ALERT.items() if k != missing}
    with pytest.raises(ValidationError):
        consumer.process(event)
    consumer._redis.xadd.assert_not_called()


def test_alert_waits_while_redis_is_down(consumer: AlertConsumer) -> None:
    consumer._redis.xadd.side_effect = [RedisConnectionError("down"), "1-0"]
    with mock.patch("ingestion.consumers.alert_consumer.time.sleep") as sleep:
        consumer.process(_ALERT)
    assert consumer._redis.xadd.call_count == 2
    sleep.assert_called_once()


def test_severity_limits() -> None:
    assert [severity(s) for s in (0.85, 0.7, 0.69)] == ["high", "medium", "low"]


# ── WebSocket ──────────────────────────────────────────────────────────────────


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("JWT_AUTH_ENABLED", "true")
    app = FastAPI()
    app.add_middleware(JWTAuthMiddleware)
    app.include_router(alerts.router)
    return TestClient(app)


def _login(tenant: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token('user', tenant)}"}


def _ticket(client: TestClient, tenant: str) -> str:
    return client.post("/ws/ticket", headers=_login(tenant)).json()["ticket"]


def _fake_redis(**methods: object) -> mock.MagicMock:
    fake = mock.MagicMock()
    fake.__aenter__ = mock.AsyncMock(return_value=fake)
    fake.__aexit__ = mock.AsyncMock(return_value=False)
    for name, effect in methods.items():
        setattr(fake, name, mock.AsyncMock(side_effect=effect))
    return fake


def test_ticket_requires_login(client: TestClient) -> None:
    assert client.post("/ws/ticket").status_code == 401


def test_ticket_does_not_open_other_endpoints(client: TestClient) -> None:
    headers = {"Authorization": f"Bearer {_ticket(client, 'acme')}"}
    assert client.post("/ws/ticket", headers=headers).status_code == 401


@pytest.mark.parametrize("kind", ["none", "garbage", "access_token", "expired"])
def test_feed_refuses_bad_tickets(client: TestClient, kind: str) -> None:
    ticket = {
        "none": "",
        "garbage": "abc",
        "access_token": create_access_token("user", "acme"),
        "expired": create_access_token(
            "user",
            "acme",
            scopes=[alerts.ALERT_STREAM_SCOPE],
            expires_in_seconds=-10,
        ),
    }[kind]
    with (
        mock.patch.object(alerts.redis, "from_url") as from_url,
        pytest.raises(WebSocketDisconnect) as refused,
        client.websocket_connect(f"/ws/alerts?ticket={ticket}&tenant_id=acme"),
    ):
        pass
    assert refused.value.code == 1008
    from_url.assert_not_called()


def test_feed_uses_the_ticket_tenant_and_sends_oldest_first(client: TestClient) -> None:
    fake = _fake_redis(
        xrevrange=[[("2-0", {"data": '{"alert_id": "b"}'}), ("1-0", {"data": "{}"})]],
        xread=[
            [["alerts:acme", [("3-0", {"data": '{"alert_id": "c"}'})]]],
            RedisConnectionError("stopped"),
        ],
    )
    url = f"/ws/alerts?ticket={_ticket(client, 'acme')}&tenant_id=globex"
    with (
        mock.patch.object(alerts.redis, "from_url", return_value=fake),
        client.websocket_connect(url) as ws,
    ):
        received = [ws.receive_json() for _ in range(4)]

    assert received == [{"type": "ready"}, {}, {"alert_id": "b"}, {"alert_id": "c"}]
    assert fake.xrevrange.call_args.args[0] == "alerts:acme"
    assert [c.args[0] for c in fake.xread.call_args_list] == [
        {"alerts:acme": "2-0"},
        {"alerts:acme": "3-0"},
    ]


def test_redis_failure_closes_the_feed_without_sample_alerts(
    client: TestClient,
) -> None:
    fake = _fake_redis(xrevrange=RedisConnectionError("down"))
    with (
        mock.patch.object(alerts.redis, "from_url", return_value=fake),
        client.websocket_connect(f"/ws/alerts?ticket={_ticket(client, 'a')}") as ws,
        pytest.raises(WebSocketDisconnect) as closed,
    ):
        ws.receive_json()
    assert closed.value.code == 1013
