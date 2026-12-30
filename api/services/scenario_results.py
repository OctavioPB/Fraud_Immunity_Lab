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
class RecallTotals:
    """Results for one attack type over the last 30 days."""

    caught: int
    trials: int
    runs: int

    @property
    def recall(self) -> float:
        return self.caught / self.trials if self.trials else 0.0


def save_run(
    evaluation: dict[str, Any], *, injected_at_ms: int, dag_run_id: str | None
) -> RecallTotals:
    """
    Save one evaluated scenario and return the new totals for its attack type.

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
                   caught, missed, no_answer, injected_at_ms)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                    injected_at_ms,
                ),
            )
            cur.executemany(
                """
                INSERT INTO scenario_outcomes
                  (tenant_id, scenario_id, transaction_id, decision, latency_ms)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                [
                    (
                        tenant_id,
                        scenario_id,
                        outcome["transaction_id"],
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
                SELECT COALESCE(SUM(caught), 0),
                       COALESCE(SUM(caught + missed + no_answer), 0),
                       COUNT(*)
                FROM scenario_runs
                WHERE tenant_id = %s AND attack_type = %s AND injected_at_ms >= %s
                  AND caught + missed > 0
                """,
                (tenant_id, evaluation["attack_type"], since_ms),
            )
            caught, trials, runs = cur.fetchone()
    finally:
        conn.close()
    return RecallTotals(caught=int(caught), trials=int(trials), runs=int(runs))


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
    }
