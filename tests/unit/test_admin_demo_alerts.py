"""Unit tests for the demo alerts created by POST /admin/seed."""

import json
import unittest.mock as mock

import pytest

from api.routers import admin


def _ring(ring_id: str, score: float, detected_at: int) -> dict:
    return {
        "ring_id": ring_id,
        "risk_score": score,
        "members": ["a", "b", "c"],
        "detected_at": detected_at,
    }


@pytest.fixture
def store() -> mock.MagicMock:
    fake = mock.MagicMock()
    fake.xrange.return_value = []
    with mock.patch.object(admin, "_redis_client", return_value=fake):
        yield fake


def _added(store: mock.MagicMock) -> list[dict]:
    return [json.loads(c.args[1]["data"]) for c in store.xadd.call_args_list]


def test_only_high_risk_rings_get_a_labelled_alert(store: mock.MagicMock) -> None:
    rings = [_ring("new", 0.95, 200), _ring("low", 0.5, 150), _ring("old", 0.88, 100)]
    admin._seed_alerts("acme", rings)

    alerts = _added(store)
    assert [a["alert_id"] for a in alerts] == ["old:100", "new:200"]  # by time
    assert all(a["demo"] is True and a["synthetic"] is True for a in alerts)
    assert {c.args[0] for c in store.xadd.call_args_list} == {"alerts:acme"}


def test_seeding_again_replaces_demo_alerts_and_keeps_real_ones(
    store: mock.MagicMock,
) -> None:
    store.xrange.return_value = [
        ("1-0", {"data": '{"alert_id": "real"}'}),
        ("2-0", {"data": '{"alert_id": "x", "demo": true}'}),
    ]
    admin._seed_alerts("acme", [])
    store.xdel.assert_called_once_with("alerts:acme", "2-0")


def test_redis_failure_is_reported(store: mock.MagicMock) -> None:
    store.xrange.side_effect = ConnectionError("down")
    [step] = admin._seed_alerts("acme", [_ring("r", 0.9, 1)])
    assert "skipped" in step
