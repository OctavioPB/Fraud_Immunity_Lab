"""Runs the detection and profile DAGs with a fake Airflow."""

import json
import unittest.mock as mock

import pytest

from tests.unit.fakes import FakeAirflow, FakeRedis


class TestScenarioCoverage:
    def _run(self, airflow: FakeAirflow, redis: FakeRedis) -> dict:
        _, dag = airflow.load("scenario_coverage_dag")
        with mock.patch("redis.from_url", return_value=redis):
            run = dag.run()
        assert set(run.states.values()) == {"success"}
        return run.results

    def test_gaps_are_ranked_and_published(self, airflow: FakeAirflow) -> None:
        redis = FakeRedis(
            {
                "detection_recall:default:phishing": "0.95",
                "scenario_count_30d:default:phishing": "4",
                "detection_recall:default:smurfing": "0.50",
            }
        )
        results = self._run(airflow, redis)

        assert results["compute_coverage_metrics"]["total_evaluated"] == 5
        gaps = results["identify_coverage_gaps"]
        assert gaps["coverage_fraction"] == 0.2
        assert gaps["below_threshold"] == ["smurfing"]
        assert "phishing" not in gaps["gaps"]
        assert gaps["gap_count"] == 9
        assert json.loads(redis.data["coverage_gaps:default"]) == gaps["gaps"]
        assert redis.data["stale_profile_count:default"] == "0"

        ranked = results["recommend_next_scenarios"]["recommendations"]
        assert [r["priority"] for r in ranked] == [1] * 8 + [2]
        assert ranked[-1]["attack_type"] == "smurfing"

    def test_threshold_comes_from_airflow(self, airflow: FakeAirflow) -> None:
        airflow.variables["DETECTION_RECALL_THRESHOLD"] = "0.4"
        redis = FakeRedis({"detection_recall:default:smurfing": "0.50"})
        assert (
            self._run(airflow, redis)["identify_coverage_gaps"]["below_threshold"] == []
        )

    def test_full_coverage_needs_no_recommendations(self, airflow: FakeAirflow) -> None:
        module, _ = airflow.load("scenario_coverage_dag")
        redis = FakeRedis(
            {
                f"detection_recall:default:{t}": "0.99"
                for t in module._CANONICAL_ATTACK_TYPES
            }
            | {"stale_profile_count:default": "7"}
        )
        results = self._run(airflow, redis)
        assert results["identify_coverage_gaps"]["gaps"] == []
        assert results["recommend_next_scenarios"]["recommendation_count"] == 0
        assert redis.data["stale_profile_count:default"] == "7"  # not overwritten

    def test_redis_down(self, airflow: FakeAirflow) -> None:
        redis = mock.MagicMock()
        redis.get.side_effect = ConnectionError("down")
        results = self._run(airflow, redis)
        assert results["compute_coverage_metrics"]["tested_attack_types"] == []
        assert results["publish_coverage_to_redis"]["published"] is False


class TestRetrainingTrigger:
    @pytest.mark.parametrize(
        ("recall", "triggered"), [("0.80", True), ("0.90", False), ("0.95", False)]
    )
    def test_threshold(
        self,
        airflow: FakeAirflow,
        monkeypatch: pytest.MonkeyPatch,
        recall: str,
        triggered: bool,
    ) -> None:
        monkeypatch.setenv("STUB_DETECTION_RECALL", recall)
        _, dag = airflow.load("model_retraining_trigger")
        run = dag.run()
        assert set(run.states.values()) == {"success"}
        assert run.results["trigger_retraining"]["triggered"] is triggered
        assert run.results["fetch_detection_metrics"]["source"] == "stub_sprint4"

    def test_shortfall(
        self, airflow: FakeAirflow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STUB_DETECTION_RECALL", "0.80")
        _, dag = airflow.load("model_retraining_trigger")
        assert dag.run().results["evaluate_recall"]["shortfall"] == 0.1

    def test_random_stub_is_a_valid_recall(
        self, airflow: FakeAirflow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("STUB_DETECTION_RECALL", raising=False)
        _, dag = airflow.load("model_retraining_trigger")
        recall = dag.run().results["fetch_detection_metrics"]["recall"]
        assert 0.84 <= recall <= 0.97


def _ring(ring_id: str, score: float, synthetic: bool = True) -> dict:
    return {
        "ring_id": ring_id,
        "risk_score": score,
        "member_count": 3,
        "member_ids": ["tok_a", "tok_b", "tok_c"],
        "signals": ["shared_ip"],
        "synthetic": synthetic,
        "total_flow": 10.0,
    }


class TestCommunityDetection:
    def _run(self, airflow: FakeAirflow, rings: list[dict], **conf: int):
        _, dag = airflow.load("community_detection_dag")
        with mock.patch("ml.graph.community_detection.CommunityDetector") as cls:
            cls.return_value.detect.return_value = {
                "rings_detected": len(rings),
                "alerts_published": 1,
                "fraud_rings": rings,
            }
            return dag.run(conf=conf), cls

    def test_reports_rings_and_alerts(self, airflow: FakeAirflow) -> None:
        run, cls = self._run(
            airflow,
            [_ring("high", 0.95), _ring("low", 0.2, synthetic=False)],
            window_days=7,
            min_cluster_size=4,
        )
        cls.assert_called_once_with(dry_run=False, dag_run_id="test-run")
        cls.return_value.detect.assert_called_once_with(
            window_days=7, min_cluster_size=4
        )
        # Members stay out of XCom
        assert (
            "member_ids" not in run.results["run_louvain_detection"]["fraud_rings"][0]
        )
        assert run.results["summarize_high_risk_alerts"]["high_risk_ring_ids"] == [
            "high"
        ]
        report = run.results["report_detection_summary"]
        assert report["detection_precision"] == 0.5
        assert report["hard_rule_6_passed"] is False
        assert report["alerts_published"] == 1

    def test_no_rings(self, airflow: FakeAirflow) -> None:
        run, _ = self._run(airflow, [])
        assert run.results["report_detection_summary"]["hard_rule_6_passed"] is True

    def test_detection_errors_fail_the_run(self, airflow: FakeAirflow) -> None:
        """An empty result would look like "no fraud found"."""
        _, dag = airflow.load("community_detection_dag")
        with mock.patch("ml.graph.community_detection.CommunityDetector") as cls:
            cls.return_value.detect.side_effect = ConnectionError("no Neo4j")
            run = dag.run()
        assert run.states["run_louvain_detection"] == "failed"
        assert run.states["report_detection_summary"] == "upstream_failed"


class TestProfileRefresh:
    @pytest.fixture(autouse=True)
    def small(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("STUB_PROFILE_REFRESH_ACCOUNTS", "3")

    def test_dry_run_makes_no_paid_calls(self, airflow: FakeAirflow) -> None:
        airflow.variables.update(
            RED_TEAM_ENABLED="true", SYNTHETIC_INJECTION_DRY_RUN="true"
        )
        _, dag = airflow.load("profile_refresh_dag")
        with mock.patch("openai.OpenAI") as openai_cls:
            run = dag.run()
        openai_cls.assert_not_called()

        health = run.results["report_profile_health"]
        assert health["profiles_rebuilt"] == 3
        assert health["synthetic_profiles_injected"] == 5
        assert health["health_status"] == "healthy"
        tokens = run.results["identify_refresh_candidates"]["candidate_tokens"]
        assert all(t.startswith("tok_") for t in tokens)

    def test_live_run_upserts_tagged_profiles(self, airflow: FakeAirflow) -> None:
        airflow.variables.update(
            RED_TEAM_ENABLED="true", SYNTHETIC_INJECTION_DRY_RUN="false"
        )
        _, dag = airflow.load("profile_refresh_dag")
        with (
            mock.patch("openai.OpenAI") as openai_cls,
            mock.patch("pinecone.Pinecone") as pinecone_cls,
        ):
            embed = openai_cls.return_value.embeddings.create
            embed.return_value.data = [mock.Mock(embedding=[0.1, 0.2])]
            run = dag.run()
        assert run.results["report_profile_health"]["health_status"] == "healthy"
        assert embed.call_count == 8
        upserts = pinecone_cls.return_value.Index.return_value.upsert.call_args_list
        metadata = [c.kwargs["vectors"][0][2] for c in upserts]
        assert [m.get("synthetic") for m in metadata] == [None] * 3 + ["true"] * 5

    def test_kill_switch_still_refreshes_real_profiles(
        self, airflow: FakeAirflow
    ) -> None:
        airflow.variables.update(
            RED_TEAM_ENABLED="false", SYNTHETIC_INJECTION_DRY_RUN="true"
        )
        _, dag = airflow.load("profile_refresh_dag")
        health = dag.run().results["report_profile_health"]
        assert health["profiles_rebuilt"] == 3
        assert health["synthetic_profiles_injected"] == 0

    def test_failures_are_reported(self, airflow: FakeAirflow) -> None:
        airflow.variables.update(
            RED_TEAM_ENABLED="true", SYNTHETIC_INJECTION_DRY_RUN="false"
        )
        _, dag = airflow.load("profile_refresh_dag")
        with (
            mock.patch(
                "ml.embeddings.profile_builder.ProfileBuilder._embed",
                side_effect=OSError("no OpenAI"),
            ),
            mock.patch(
                "ml.embeddings.synthetic_profile_injector.SyntheticProfileInjector._embed",
                return_value=[0.1],
            ),
            mock.patch("pinecone.Pinecone", side_effect=OSError("no Pinecone")),
        ):
            health = dag.run().results["report_profile_health"]
        assert health["rebuild_errors"] == 3
        assert health["synthetic_injection_failures"] == 5
        assert health["health_status"] == "degraded"
