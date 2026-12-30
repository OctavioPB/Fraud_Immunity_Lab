"""
attack_orchestrator — Master Red-Team DAG
=========================================

Runs a full synthetic fraud attack cycle on a configurable schedule:

  select_scenario
      ↓
  check_kill_switch         ← aborts entire run if RED_TEAM_ENABLED=false
      ↓
  generate_synthetic_fraud  ← LLM agent call (a placeholder in a dry run)
      ↓
  validate_output           ← structural + PII validation gate
      ↓
  inject_to_kafka           ← publishes synthetic events; respects DRY_RUN flag
      ↓
  log_to_audit              ← immutable record on synthetic_audit topic (Hard Rule #7)
      ↓
  trigger_detection_eval    ← drift detector check (skipped in a dry run)
      ↓
  record_results            ← saves the outcomes and updates the Immunity Score

XCom discipline: only compact JSON flows between tasks: the scenario, and the injected
transactions with tokenized accounts, so detection is tested on exactly those events.

Kill-switch: RED_TEAM_ENABLED Airflow Variable (or env var) is checked in
check_kill_switch. Any false value raises AirflowSkipException and skips all
downstream tasks within the same DAG run.

Secrets: Kafka + OpenAI credentials come from Airflow Connections
(kafka_default, openai_default). Env vars are the local-dev fallback only.
"""

import json
import os
import random
from pathlib import Path
from typing import Any

from airflow.decorators import dag, task
from airflow.exceptions import AirflowFailException, AirflowSkipException
from airflow.utils.dates import days_ago

from red_team.dags.shared.dag_utils import (
    assert_red_team_enabled,
    get_budget_cap_usd,
    get_dag_run_id,
    get_red_team_enabled,
    is_dry_run,
)

_SCENARIOS_DIR = Path(__file__).parent.parent / "scenarios"
_SCHEDULE = os.getenv("ATTACK_ORCHESTRATOR_SCHEDULE", "0 */6 * * *")  # every 6h staging


def _audit_injection(
    validated_result: dict[str, Any],
    *,
    injected_at_ms: int,
    dag_run_id: str,
    dry_run: bool,
) -> None:
    """Append the audit record for events that were injected. (Hard Rule #7)"""
    from red_team.agents.audit import AuditProducer, make_audit_record

    scenario = json.loads(validated_result["scenario_json"])
    audit = AuditProducer(dry_run=dry_run)
    audit.append(
        make_audit_record(
            scenario_id=validated_result["scenario_id"],
            attack_type=scenario["attack_type"],
            agent_class="attack_orchestrator",
            agent_version=scenario.get("agent_version", "1.0.0"),
            # The attacker agent's own record has the cost
            cost_usd=0.0,
            validation_passed=True,
            pii_detected=validated_result["pii_detected"],
            injected_at_ms=injected_at_ms,
            dag_run_id=dag_run_id,
            dry_run=dry_run,
        )
    )
    audit.flush()


doc_md = """
## attack_orchestrator

**Purpose**: Drive one complete synthetic fraud attack cycle per run.

**Trigger conditions**:
- Scheduled: every 6 hours in staging (configurable via `ATTACK_ORCHESTRATOR_SCHEDULE`)
- Manual: trigger with optional `conf = {"scenario_yaml": "<filename>"}` to pin a
  scenario, and `"tenant_id"` to choose whose detector is tested (default: `default`)
- Production: manual-trigger only (`schedule_interval=None`) unless explicitly changed

**Kill-switch**: Set Airflow Variable `RED_TEAM_ENABLED = false` to stop all activity.
The `check_kill_switch` task will raise `AirflowSkipException` and all downstream tasks
are skipped within one DAG evaluation cycle.

**Dry run**: Set Airflow Variable `SYNTHETIC_INJECTION_DRY_RUN = true`. Nothing is sent
to Kafka and no paid OpenAI call is made: the agent returns a placeholder scenario and
the detection evaluation is skipped. Audit records are only logged.

**Dependencies**:
- Airflow Connections: `kafka_default`, `openai_default`
- Airflow Variables: `RED_TEAM_ENABLED`, `SYNTHETIC_INJECTION_DRY_RUN`,
  `AGENT_BUDGET_USD_PER_RUN`
- Kafka topics: `transactions`, `logins`, `devices`, `synthetic_audit` (must pre-exist)

**XCom keys produced**:
- `scenario_id` (str) — UUID for the generated scenario
- `scenario_dict` (str, JSON) — compact ScenarioConfig for downstream tasks
- `injection_result` (str, JSON) — InjectionResult summary

**Hard Rules enforced**:
- #3 synthetic tag on every event (delegated to SyntheticProducer)
- #5 kill-switch in check_kill_switch task
- #7 audit record in log_to_audit task (append-only)
"""


@dag(
    dag_id="attack_orchestrator",
    schedule_interval=_SCHEDULE,
    start_date=days_ago(1),
    catchup=False,
    max_active_runs=1,
    tags=["red_team"],
    doc_md=doc_md,
    default_args={
        "retries": 1,
        "retry_delay": 30,
    },
)
def attack_orchestrator() -> None:

    @task(task_id="check_kill_switch")
    def check_kill_switch(**context: Any) -> str:
        """
        Gate task — raises AirflowSkipException if RED_TEAM_ENABLED is not true.
        All downstream tasks depend on this; Airflow skips them automatically.
        """
        if not get_red_team_enabled():
            raise AirflowSkipException(
                "RED_TEAM_ENABLED is not 'true'. "
                "Set Airflow Variable RED_TEAM_ENABLED=true to enable. (Hard Rule #5)"
            )
        dag_run_id = get_dag_run_id(context)
        return dag_run_id or "manual"

    @task(task_id="select_scenario")
    def select_scenario(**context: Any) -> str:
        """
        Pick which scenario YAML to run this cycle.

        Priority order:
          1. DAG run conf["scenario_yaml"] — manual override
          2. Least-recently-run scenario (rotation logic stub — full in Sprint 7)
          3. Random selection from library
        """
        assert_red_team_enabled()

        dag_run = context.get("dag_run")
        conf = getattr(dag_run, "conf", {}) or {}
        pinned = conf.get("scenario_yaml")

        yaml_files = sorted(_SCENARIOS_DIR.glob("*.yaml"))
        if not yaml_files:
            raise RuntimeError(f"No scenario YAML files found in {_SCENARIOS_DIR}")

        if pinned:
            target = _SCENARIOS_DIR / pinned
            if not target.exists():
                raise FileNotFoundError(f"Pinned scenario not found: {pinned}")
            chosen = str(target.name)
        else:
            chosen = random.choice(yaml_files).name

        import structlog

        structlog.get_logger(__name__).info("scenario_selected", scenario_yaml=chosen)
        return chosen

    @task(task_id="generate_synthetic_fraud")
    def generate_synthetic_fraud(scenario_yaml: str, dag_run_id: str) -> dict[str, Any]:
        """
        Load scenario YAML, select the matching attacker agent, call
        generate_scenario().
        Returns scenario_id, scenario_json, dry_run and pii_detected — compact; no
        event payloads.
        """
        assert_red_team_enabled()

        import os as _os

        _os.environ["OPENAI_API_KEY"] = _os.getenv("OPENAI_API_KEY", "")

        from red_team.agents.account_takeover_agent import AccountTakeoverAgent
        from red_team.agents.laundering_agent import LaunderingAgent
        from red_team.agents.phishing_agent import PhishingAgent
        from red_team.scenarios.schema import load_scenario

        scenario_cfg = load_scenario(_SCENARIOS_DIR / scenario_yaml)
        budget = get_budget_cap_usd()

        _AGENT_MAP = {
            "phishing": PhishingAgent,
            "credential_stuffing": PhishingAgent,
            "money_laundering": LaunderingAgent,
            "mule_account": LaunderingAgent,
            "smurfing": LaunderingAgent,
            "account_takeover": AccountTakeoverAgent,
            "card_fraud": PhishingAgent,
            "synthetic_identity": AccountTakeoverAgent,
            "first_party_fraud": LaunderingAgent,
            "friendly_fraud": PhishingAgent,
        }

        agent_cls = _AGENT_MAP.get(scenario_cfg.attack_type, PhishingAgent)
        agent = agent_cls(budget_usd=budget, dry_run=is_dry_run())

        generated = agent.generate_scenario(
            complexity=scenario_cfg.complexity,
            target_segment=scenario_cfg.target_segment,
            evasion_tactics=scenario_cfg.evasion_tactics,
        )

        # The library file says what is tested. The agent may name a related type, and
        # the result would then count for the wrong one.
        generated.attack_type = scenario_cfg.attack_type

        import structlog

        structlog.get_logger(__name__).info(
            "scenario_generated_in_dag",
            scenario_id=generated.scenario_id,
            attack_type=generated.attack_type,
            cost_usd=agent.total_cost_usd,
            dag_run_id=dag_run_id,
            dry_run=agent.dry_run,
        )

        return {
            "scenario_id": generated.scenario_id,
            "scenario_json": generated.model_dump_json(),
            "dry_run": agent.dry_run,
            "pii_detected": agent.pii_detected,
        }

    @task(task_id="validate_output")
    def validate_output(generation_result: dict[str, Any]) -> dict[str, Any]:
        """
        Final validation gate before injection.
        Re-runs the full validate_and_sanitize pipeline on the generated scenario.
        Raises on validation failure — the inject task is skipped.
        """
        assert_red_team_enabled()

        import structlog

        from red_team.agents.validators import validate_and_sanitize

        scenario_id = generation_result["scenario_id"]
        data = json.loads(generation_result["scenario_json"])

        result, sanitized = validate_and_sanitize(data)
        if not result.valid:
            raise ValueError(
                f"Scenario {scenario_id} failed post-generation validation: "
                f"{result.errors}"
            )

        structlog.get_logger(__name__).info(
            "scenario_validated",
            scenario_id=scenario_id,
            pii_detected=result.has_pii,
        )

        return {
            "scenario_id": scenario_id,
            "scenario_json": json.dumps(sanitized),
            "dry_run": generation_result["dry_run"],
            # The agent already removed what it found, so a clean result here is normal
            "pii_detected": generation_result["pii_detected"] or result.has_pii,
        }

    @task(task_id="inject_to_kafka")
    def inject_to_kafka(
        validated_result: dict[str, Any],
        dag_run_id: str,
    ) -> dict[str, Any]:
        """
        Translate the validated ScenarioConfig into Kafka events and publish.
        Respects SYNTHETIC_INJECTION_DRY_RUN — a dry run only logs events.
        Returns a summary and, for a live run, the transactions to test detection on.
        Fails if Kafka does not accept every event. Retries only if none were sent.
        """
        assert_red_team_enabled()

        from red_team.dags.shared.kafka_injector import (
            InjectionError,
            inject_scenario,
        )

        # A placeholder is never sent live, even if the setting changed mid-run
        dry_run = validated_result["dry_run"] or is_dry_run()
        scenario = json.loads(validated_result["scenario_json"])
        if not dry_run:
            from ml.embeddings.pii_tokenizer import PIITokenizer

            # Created first: a missing secret must fail before anything is sent
            tokenizer = PIITokenizer()

        try:
            injection = inject_scenario(
                scenario_id=validated_result["scenario_id"],
                scenario_dict=scenario,
                dag_run_id=dag_run_id,
                dry_run=dry_run,
            )
        except InjectionError as exc:
            if exc.delivered == 0:
                raise
            # Some events are in Kafka: log_to_audit will not run, so audit them here,
            # and do not retry, which would send them twice.
            _audit_injection(
                validated_result,
                injected_at_ms=exc.injected_at_ms,
                dag_run_id=dag_run_id,
                dry_run=False,
            )
            raise AirflowFailException(str(exc)) from exc

        return {
            "scenario_id": injection.scenario_id,
            "attack_type": injection.attack_type,
            "total_events": injection.total_events,
            "injected_at_ms": injection.injected_at_ms,
            "dry_run": injection.dry_run,
            "target_segment": scenario["target_segment"],
            "transactions": [
                {
                    **record,
                    "account_id": tokenizer.tokenize(record["account_id"]),
                    # Without the attack type, which the detector must not see
                    "metadata": {
                        k: record["metadata"][k] for k in ("synthetic", "origin")
                    },
                }
                for record in (injection.transactions if not dry_run else [])
            ],
        }

    @task(task_id="log_to_audit")
    def log_to_audit(
        injection_summary: dict[str, Any],
        validated_result: dict[str, Any],
        dag_run_id: str,
    ) -> str:
        """
        Append immutable audit record to synthetic_audit Kafka topic. (Hard Rule #7)
        Runs after a complete injection; inject_to_kafka audits a partial one itself.
        """
        _audit_injection(
            validated_result,
            injected_at_ms=injection_summary["injected_at_ms"],
            dag_run_id=dag_run_id,
            # What the injection did, not a second read of the flag: a live injection
            # must always leave an audit record.
            dry_run=injection_summary["dry_run"],
        )
        return injection_summary["scenario_id"]

    @task(task_id="trigger_detection_eval")
    def trigger_detection_eval(
        scenario_id: str, injection_summary: dict[str, Any], **context: Any
    ) -> dict[str, Any]:
        """
        Run the detector on the transactions that were injected, and on ordinary
        payments of the same accounts to measure false alarms.

        Hard Rule #6: a scenario type is only considered safe to deploy when the
        detection layer demonstrates ≥ 90% recall in staging.
        """
        import structlog

        log = structlog.get_logger(__name__)

        # Each payment and each account's history costs a paid embedding call
        if injection_summary["dry_run"] or is_dry_run():
            log.info("detection_eval_skipped_dry_run", scenario_id=scenario_id)
            return {"scenario_id": scenario_id, "eval_status": "skipped_dry_run"}

        from ml.anomaly.anomaly_pipeline import run_scenario_detection_eval

        conf = getattr(context.get("dag_run"), "conf", None) or {}
        result = run_scenario_detection_eval(
            scenario_id=scenario_id,
            attack_type=injection_summary["attack_type"],
            transactions=injection_summary["transactions"],
            tenant_id=conf.get("tenant_id")
            or os.getenv("DEFAULT_TENANT_ID", "default"),
            account_segment=injection_summary["target_segment"],
        )

        if result["eval_status"] == "complete" and not result["hard_rule_6_passed"]:
            log.warning(
                "hard_rule_6_violation_detected",
                scenario_id=scenario_id,
                attack_type=result["attack_type"],
                recall=result["recall"],
                action_required=(
                    "Recall below 0.90. This scenario type MUST NOT be promoted "
                    "to production. Trigger model retraining via "
                    "model_retraining_trigger DAG. (Hard Rule #6)"
                ),
            )
        return result

    @task(task_id="record_results")
    def record_results(
        evaluation: dict[str, Any], injection_summary: dict[str, Any], dag_run_id: str
    ) -> dict[str, Any]:
        """
        Save the outcomes in PostgreSQL and update the Immunity Score.
        A separate task, so that a retry does not repeat the paid detection calls.
        """
        if not evaluation.get("outcomes"):
            return {"score_updated": False, "reason": evaluation["eval_status"]}

        from api.services.scenario_results import record_results as save

        return save(
            evaluation,
            injected_at_ms=injection_summary["injected_at_ms"],
            dag_run_id=dag_run_id,
        )

    # ── Task wiring ────────────────────────────────────────────────────────────
    dag_run_id = check_kill_switch()
    scenario_yaml = select_scenario()
    generation = generate_synthetic_fraud(scenario_yaml, dag_run_id)
    validated = validate_output(generation)
    injection = inject_to_kafka(validated, dag_run_id)
    audit_id = log_to_audit(injection, validated, dag_run_id)
    evaluation = trigger_detection_eval(audit_id, injection)
    record_results(evaluation, injection, dag_run_id)


# Instantiate the DAG
attack_orchestrator_dag = attack_orchestrator()
