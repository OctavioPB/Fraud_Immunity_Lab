"""Ordinary payments, and the real detector's reaction to them."""

import math
import re
import unittest.mock as mock

import pytest

from ingestion.producers.synthetic_producer import SyntheticProducer
from ml.anomaly.anomaly_pipeline import (
    _build_transaction_text,
    run_scenario_detection_eval,
)
from ml.anomaly.normal_behavior import simulate_account
from tests.unit.fakes import FakeKafka, FakeRedis

_NOW = 1_790_000_000_000


def test_payments_look_like_injected_ones_except_for_behavior() -> None:
    """Otherwise the detector could tell them apart by format."""
    injected = SyntheticProducer(dry_run=True).build_transaction()
    history, new_payments = simulate_account("tok_a", now_ms=_NOW)

    def lines(event: dict) -> list[str]:
        return [x.split(":")[0] for x in _build_transaction_text(event).split("\n")]

    for payment in [*history, *new_payments]:
        assert payment.keys() == injected.keys()
        assert payment["metadata"] == injected["metadata"]
        assert lines(payment) == lines(injected)


def test_new_payments_follow_the_history() -> None:
    for i in range(50):
        history, new_payments = simulate_account(f"tok_{i}", now_ms=_NOW)
        last = history[-1]["timestamp"]
        for payment in new_payments:
            for habit in ("currency", "channel", "account_id"):
                assert payment[habit] in {h[habit] for h in history}
            assert last < payment["timestamp"] < _NOW
            assert payment["amount"] > 0


def test_a_retry_gets_the_same_customer() -> None:
    first = simulate_account("tok_a", now_ms=_NOW)
    assert simulate_account("tok_a", now_ms=_NOW) == first
    assert simulate_account("tok_b", now_ms=_NOW) != first


def _embed_amount(*, input: str, **_: object) -> mock.Mock:  # noqa: A002
    """Stands in for OpenAI: the direction of the vector depends on the amount."""
    amount = float(re.search(r"(?:transaction|median) amount: ([\d.]+)", input)[1])
    angle = math.log10(amount) * 0.6
    return mock.Mock(data=[mock.Mock(embedding=[math.cos(angle), math.sin(angle)])])


@pytest.mark.parametrize(("amount", "caught"), [(9_000.0, 3), (None, 0)])
def test_real_detector_compares_with_the_history(
    amount: float | None, caught: int
) -> None:
    """An attack unlike the account's habits is caught; one that copies them is not."""
    attacks = []
    for i in range(3):
        [payment, *_], _new = simulate_account(f"tok_{i}")
        attacks.append({**payment, "amount": amount or payment["amount"]})

    index = mock.Mock()
    index.query.return_value = {"matches": []}
    with (
        mock.patch("openai.OpenAI") as openai_cls,
        mock.patch("pinecone.Pinecone") as pinecone,
        mock.patch("redis.from_url", return_value=FakeRedis()),
        mock.patch("confluent_kafka.Producer", return_value=FakeKafka()),
    ):
        openai_cls.return_value.embeddings.create.side_effect = _embed_amount
        pinecone.return_value.Index.return_value = index
        result = run_scenario_detection_eval("sid", "phishing", attacks)

    assert result["caught"] == caught
    assert result["false_alarms"] == 0
    assert result["normal_passed"] == 9
    # Nothing made up is stored with, or read from, the real profiles
    index.upsert.assert_not_called()
    index.fetch.assert_not_called()
