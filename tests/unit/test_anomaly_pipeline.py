"""
Unit tests for ml/anomaly/anomaly_pipeline.py.

Verifies the pipeline helper functions without Celery, OpenAI, or Pinecone.
Mocks external clients; tests transaction text serialization, chain dispatch,
and scenario detection eval logic.
"""

import time
import unittest.mock as mock

import pytest

from ml.anomaly.anomaly_pipeline import (
    _build_transaction_text,
    run_scenario_detection_eval,
)


def _make_transaction_event(
    transaction_id: str = "tx-001",
    amount: float = 150.0,
    channel: str = "card_not_present",
) -> dict:
    return {
        "transaction_id": transaction_id,
        "account_id": "tok_test_account",
        "amount": amount,
        "currency": "USD",
        "merchant_id": "merchant-001",
        "timestamp": int(time.time() * 1000),
        "channel": channel,
        "metadata": {
            "category": "retail",
            "geo_country": "US",
        },
    }


class TestBuildTransactionText:
    def test_includes_amount(self) -> None:
        event = _make_transaction_event(amount=99.99)
        text = _build_transaction_text(event)
        assert "99.99" in text

    def test_includes_currency(self) -> None:
        event = _make_transaction_event()
        text = _build_transaction_text(event)
        assert "USD" in text

    def test_includes_channel(self) -> None:
        event = _make_transaction_event(channel="ach")
        text = _build_transaction_text(event)
        assert "ach" in text

    def test_includes_merchant(self) -> None:
        event = _make_transaction_event()
        text = _build_transaction_text(event)
        assert "merchant-001" in text

    def test_includes_category(self) -> None:
        event = _make_transaction_event()
        text = _build_transaction_text(event)
        assert "retail" in text

    def test_includes_country(self) -> None:
        event = _make_transaction_event()
        text = _build_transaction_text(event)
        assert "US" in text

    def test_includes_hour_of_day(self) -> None:
        # timestamp in Jan 2026 noon UTC
        event = _make_transaction_event()
        event["timestamp"] = 12 * 3_600_000  # 12:00 UTC epoch day 1
        text = _build_transaction_text(event)
        assert "hour of day:" in text

    def test_no_raw_account_id_in_text(self) -> None:
        event = _make_transaction_event()
        event["account_id"] = "SENSITIVE-ACC-999"
        text = _build_transaction_text(event)
        # account_id is in the event dict but _build_transaction_text should not output
        # it
        assert "SENSITIVE-ACC-999" not in text

    def test_no_synthetic_tag_in_text(self) -> None:
        event = _make_transaction_event()
        event["metadata"]["synthetic"] = "true"
        text = _build_transaction_text(event)
        # synthetic tag should not pollute the embedding feature space
        assert "synthetic" not in text


def _injected(count: int) -> list[dict]:
    return [
        {
            **_make_transaction_event(),
            "transaction_id": f"tx-{i}",
            "account_id": f"t{i}",
        }
        for i in range(count)
    ]


class TestRunScenarioDetectionEval:
    def _run(self, answers: list, **kwargs: str) -> tuple[dict, mock.MagicMock]:
        """`answers`: True or False for flagged or not, or an exception."""
        effects = [a if isinstance(a, Exception) else {"flagged": a} for a in answers]
        target = "ml.anomaly.anomaly_pipeline.run_detection_pipeline"
        with mock.patch(target, side_effect=effects) as pipeline:
            result = run_scenario_detection_eval(
                "sid", "phishing", _injected(len(answers)), **kwargs
            )
        return result, pipeline

    def test_each_transaction_gets_a_decision(self) -> None:
        result, _ = self._run([True, False, RuntimeError("Pinecone down")])
        assert [(o["transaction_id"], o["decision"]) for o in result["outcomes"]] == [
            ("tx-0", "caught"),
            ("tx-1", "missed"),
            ("tx-2", "no_answer"),
        ]
        assert result["scenario_id"] == "sid"
        assert result["attack_type"] == "phishing"
        assert result["eval_status"] == "complete"
        # No answer counts as missed
        assert result["recall"] == pytest.approx(1 / 3, abs=1e-4)

    @pytest.mark.parametrize(
        ("caught", "passed"), [(10, True), (9, True), (8, False), (0, False)]
    )
    def test_hard_rule_6_needs_90_percent(self, caught: int, passed: bool) -> None:
        result, _ = self._run([i < caught for i in range(10)])
        assert result["recall"] == pytest.approx(caught / 10)
        assert result["hard_rule_6_passed"] is passed

    def test_detector_down(self) -> None:
        result, _ = self._run([OSError(), OSError()])
        assert result["eval_status"] == "no_answer"
        assert result["hard_rule_6_passed"] is False

    def test_no_transactions(self) -> None:
        result, _ = self._run([])
        assert result["eval_status"] == "no_transactions"
        assert result["hard_rule_6_passed"] is False

    def test_detector_gets_the_injected_event_and_tenant(self) -> None:
        _, pipeline = self._run([True], tenant_id="acme", account_segment="high_value")
        call = pipeline.call_args
        event, account_token = call.args
        assert (event["transaction_id"], account_token) == ("tx-0", "t0")
        assert call.kwargs["tenant_id"] == "acme"
        assert call.kwargs["account_segment"] == "high_value"

    def test_label_does_not_change_what_the_detector_reads(self) -> None:
        """Only the tag or the attack type differs, so the text must be the same."""
        event = _make_transaction_event()
        labelled = {
            **event,
            "metadata": {
                **event["metadata"],
                "synthetic": "true",
                "origin": "red_team",
                "attack_type": "smurfing",
                "scenario_id": "sid",
            },
        }
        assert _build_transaction_text(labelled) == _build_transaction_text(event)
