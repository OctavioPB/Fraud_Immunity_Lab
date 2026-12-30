"""
scenario_results — stores what the detector decided about each injected attack.

PostgreSQL is the source of truth. Redis holds the 30-day totals that the Immunity
Score reads.
"""

import time
from dataclasses import dataclass
from typing import Any

import structlog

from api.db.connection import get_database_url
from api.services.score_calculator import _SCENARIO_WINDOW_MS, ScoreCalculator

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class Totals:
    """
    Results of the last 30 days. Recall is for one attack type; false alarms are for
    the whole tenant, because ordinary payments have no attack type.
    """

    caught: int
    trials: int
    runs: int
    false_alarms: int
    normal_answered: int

    @property
    def recall(self) -> float:
        return self.caught / self.trials if self.trials else 0.0

    @property
    def false_alarm_rate(self) -> float | None:
        """None if no ordinary payment was tested."""
        if not self.normal_answered:
            return None
        return self.false_alarms / self.normal_answered


def save_run(
    evaluation: dict[str, Any], *, injected_at_ms: int, dag_run_id: str | None
) -> Totals:
    """
    Save one evaluated scenario and return the new totals.

    `evaluation` is the output of run_scenario_detection_eval(). Saving the same
    scenario twice changes nothing, so the task can be retried.
    """
    import psycopg2

    tenant_id, scenario_id = evaluation["tenant_id"], evaluation["scenario_id"]
    since_ms = int(time.time() * 1000) - _SCENARIO_WINDOW_MS
    conn = psycopg2.connect(get_database_url())
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO scenario_runs
                  (tenant_id, scenario_id, attack_type, detector, dag_run_id,
                   caught, missed, no_answer, false_alarms, normal_passed,
                   normal_no_answer, injected_at_ms)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                (
                    tenant_id,
                    scenario_id,
                    evaluation["attack_type"],
                    evaluation["detector"],
                    dag_run_id,
                    evaluation["caught"],
                    evaluation["missed"],
                    evaluation["no_answer"],
                    evaluation["false_alarms"],
                    evaluation["normal_passed"],
                    evaluation["normal_no_answer"],
                    injected_at_ms,
                ),
            )
            cur.executemany(
                """
                INSERT INTO scenario_outcomes
                  (tenant_id, scenario_id, transaction_id, is_attack, decision,
                   latency_ms)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                [
                    (
                        tenant_id,
                        scenario_id,
                        outcome["transaction_id"],
                        outcome["is_attack"],
                        outcome["decision"],
                        outcome["latency_ms"],
                    )
                    for outcome in evaluation["outcomes"]
                ],
            )
            # A run without a single answer says the detector was down, not that it
            # missed the attack. In other runs, no answer counts as missed.
            cur.execute(
                """
                SELECT COALESCE(SUM(caught) FILTER (WHERE attack_type = %s), 0),
                       COALESCE(SUM(caught + missed + no_answer)
                                FILTER (WHERE attack_type = %s), 0),
                       COUNT(*) FILTER (WHERE attack_type = %s),
                       COALESCE(SUM(false_alarms), 0),
                       COALESCE(SUM(false_alarms + normal_passed), 0)
                FROM scenario_runs
                WHERE tenant_id = %s AND injected_at_ms >= %s AND caught + missed > 0
                """,
                (*[evaluation["attack_type"]] * 3, tenant_id, since_ms),
            )
            totals = Totals(*map(int, cur.fetchone()))
    finally:
        conn.close()
    return totals


def record_results(
    evaluation: dict[str, Any], *, injected_at_ms: int, dag_run_id: str | None
) -> dict[str, Any]:
    """Save a run and update the score. Raises if either store is unavailable."""
    totals = save_run(evaluation, injected_at_ms=injected_at_ms, dag_run_id=dag_run_id)
    answered = evaluation["caught"] + evaluation["missed"] > 0
    if answered:
        ScoreCalculator().record_scenario_run(
            evaluation["tenant_id"],
            evaluation["attack_type"],
            recall=totals.recall,
            scenario_count=totals.runs,
            last_run_ms=injected_at_ms,
            false_alarm_rate=totals.false_alarm_rate,
            normal_count=totals.normal_answered,
        )
    else:
        log.warning(
            "scenario_run_not_scored",
            scenario_id=evaluation["scenario_id"],
            reason="The detector did not answer for any transaction",
        )
    return {
        "score_updated": answered,
        "recall_30d": round(totals.recall, 4),
        "transactions_30d": totals.trials,
        "runs_30d": totals.runs,
        "false_alarm_rate_30d": totals.false_alarm_rate,
    }
