"""
Sprint 12 gate: attack results reach the Immunity Score.

Runs the attack_orchestrator workflow against real Kafka, PostgreSQL and Redis. Only
the AI agent's answer and the detector's decision are replaced.

    FIL_INTEGRATION=1 pytest tests/integration/test_score_loop.py -m integration
"""

import itertools
import json
import os
import unittest.mock as mock
import uuid
from collections.abc import Iterator

import pytest

from tests.unit.fakes import DagRun, FakeAirflow

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("FIL_INTEGRATION"), reason="set FIL_INTEGRATION=1 to run"
    ),
]

_PHISHING = "07_phishing_spear.yaml"  # injects 3 transactions
_AGENT_ANSWER = {
    "attack_type": "phishing",
    "complexity": "high",
    "target_segment": "retail_banking",
    "evasion_tactics": ["vpn"],
    "transaction_pattern": {"note": "small amounts"},
    "expected_detection_signals": ["drift"],
}


@pytest.fixture(autouse=True)
def live_red_team(airflow: FakeAirflow, red_team_enabled: None) -> Iterator[None]:
    airflow.variables["RED_TEAM_ENABLED"] = "true"
    airflow.variables["SYNTHETIC_INJECTION_DRY_RUN"] = "false"
    with mock.patch("openai.OpenAI") as openai_cls:
        response = openai_cls.return_value.chat.completions.create.return_value
        response.choices[0].message.content = json.dumps(_AGENT_ANSWER)
        response.usage.prompt_tokens = response.usage.completion_tokens = 1
        yield


@pytest.fixture
def tenant() -> str:
    return f"it-{uuid.uuid4().hex[:8]}"


def _attack(
    airflow: FakeAirflow,
    tenant: str,
    *answers: bool | Exception,
    false_alarms: bool = False,
) -> DagRun:
    """
    Run one attack. The detector gives `answers`, one per injected transaction, then
    flags every ordinary payment or none.
    """
    effects = itertools.chain(
        (a if isinstance(a, Exception) else {"flagged": a} for a in answers),
        itertools.repeat({"flagged": false_alarms}),
    )
    _, dag = airflow.load("attack_orchestrator")
    target = "ml.anomaly.anomaly_pipeline.run_detection_pipeline"
    with mock.patch(target, side_effect=effects):
        run = dag.run(conf={"scenario_yaml": _PHISHING, "tenant_id": tenant})
    assert set(run.states.values()) == {"success"}, run.errors
    return run


def _score(tenant: str) -> dict:
    from api.services.score_calculator import ScoreCalculator

    return ScoreCalculator().get_score(tenant)[0]


def _query(sql: str, tenant: str) -> list[tuple]:
    import psycopg2

    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql, (tenant,))
            return cur.fetchall()
    finally:
        conn.close()


def test_caught_attacks_raise_the_score_and_missed_ones_lower_it(
    airflow: FakeAirflow, tenant: str
) -> None:
    untested = _score(tenant)["score"]
    _attack(airflow, tenant, True, True, True)
    caught = _score(tenant)
    assert caught["score"] > untested
    assert caught["components"]["detection_coverage"] == pytest.approx(0.1)

    # 3 of 6 caught is below the 90% target
    _attack(airflow, tenant, False, False, False)
    missed = _score(tenant)
    assert missed["score"] < caught["score"]
    assert missed["components"]["detection_coverage"] == 0
    print("scores:", untested, caught["score"], missed["score"])


def test_tenants_are_independent(airflow: FakeAirflow, tenant: str) -> None:
    other = f"{tenant}-b"
    _attack(airflow, tenant, True, True, True)
    _attack(airflow, other, False, False, False)
    assert _score(tenant)["components"]["detection_coverage"] == pytest.approx(0.1)
    assert _score(other)["components"]["detection_coverage"] == 0


def test_outcomes_are_stored_once(airflow: FakeAirflow, tenant: str) -> None:
    from api.services.scenario_results import record_results

    run = _attack(airflow, tenant, True, False, OSError("timeout"))
    sent = run.results["inject_to_kafka"]["transactions"]
    stored = _query(
        "SELECT transaction_id, decision FROM scenario_outcomes "
        "WHERE tenant_id = %s AND is_attack",
        tenant,
    )
    decisions = ["caught", "missed", "no_answer"]
    assert dict(stored) == {
        t["transaction_id"]: d for t, d in zip(sent, decisions, strict=True)
    }

    first = run.results["record_results"]
    assert first["recall_30d"] == pytest.approx(1 / 3, abs=1e-4)
    again = record_results(
        run.results["trigger_detection_eval"],
        injected_at_ms=run.results["inject_to_kafka"]["injected_at_ms"],
        dag_run_id="retry",
    )
    assert again == first


def test_false_alarms_lower_the_score(airflow: FakeAirflow, tenant: str) -> None:
    """A detector that flags everything must not look good."""
    careful, flags_all = tenant, f"{tenant}-b"
    _attack(airflow, careful, True, True, True)
    run = _attack(airflow, flags_all, True, True, True, false_alarms=True)
    assert run.results["record_results"]["false_alarm_rate_30d"] == 1.0

    good, bad, untested = _score(careful), _score(flags_all), _score(f"{tenant}-c")
    assert good["components"]["false_positive_health"] == 1.0
    assert bad["components"]["false_positive_health"] == 0.0
    assert bad["score"] < untested["score"] < good["score"]
    print("scores:", good["score"], bad["score"], untested["score"])

    # A careful run brings the rate down
    _attack(airflow, flags_all, True, True, True)
    assert 0 < _score(flags_all)["components"]["false_positive_health"] < 1


def test_detector_outage_does_not_change_the_score(
    airflow: FakeAirflow, tenant: str
) -> None:
    _attack(airflow, tenant, True, True, True)
    before = _score(tenant)["score"]
    _attack(airflow, tenant, OSError(), OSError(), OSError())
    assert _score(tenant)["score"] == before
    runs = _query(
        "SELECT no_answer FROM scenario_runs WHERE tenant_id = %s ORDER BY no_answer",
        tenant,
    )
    assert runs == [(0,), (3,)]


def test_reset_removes_attack_results(airflow: FakeAirflow, tenant: str) -> None:
    from api.routers.admin import _reset_postgres, _reset_redis

    _attack(airflow, tenant, True, True, True)
    _reset_redis(tenant)
    assert "1 attack run(s)" in _reset_postgres(tenant)[0]
    assert _query("SELECT 1 FROM scenario_outcomes WHERE tenant_id = %s", tenant) == []
    # The deleted run no longer counts
    result = _attack(airflow, tenant, False, False, False).results["record_results"]
    assert result["transactions_30d"] == 3
