"""The script that checks the detector's limit. No test calls OpenAI."""

import unittest.mock as mock
from pathlib import Path

import pytest

from ml.anomaly import check_threshold
from ml.anomaly.check_threshold import (
    ACCOUNTS,
    PAYMENTS_PER_ATTACK,
    Sample,
    Scores,
    build_sample,
    flagged_share,
    report,
    score_sample,
    separation,
    suggest_limit,
)


@pytest.fixture(autouse=True)
def _no_side_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(check_threshold, "load_dotenv", lambda: None)
    monkeypatch.setattr(check_threshold.structlog, "configure", lambda **_: None)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


@pytest.fixture
def openai() -> mock.Mock:
    with mock.patch("openai.OpenAI") as client:
        yield client


def test_sample_has_every_attack_type_and_never_uses_kafka() -> None:
    with mock.patch("ingestion.producers.synthetic_producer.Producer") as kafka:
        sample = build_sample()
    kafka.assert_not_called()
    assert len(sample.profiles) == ACCOUNTS
    assert len(sample.ordinary) == ACCOUNTS * 3
    assert len(sample.attacks) == 10
    assert {len(p) for p in sample.attacks.values()} == {PAYMENTS_PER_ATTACK}
    # The detector must not be told the answer
    payments = [t for ps in sample.attacks.values() for _, t in ps]
    assert not any(w in t for t in payments for w in ("synthetic", *sample.attacks))


def test_payments_are_compared_with_their_own_profile() -> None:
    sample = Sample(["A", "B"], [(0, "a"), (1, "b")], {"x": [(0, "b")]})
    vectors = {"A": [1, 0], "a": [1, 0], "B": [0, 1], "b": [0, 1]}
    scores = score_sample(sample, lambda texts: [vectors[t] for t in texts])
    assert scores == Scores([1, 1], [0, 0], {"x": [0]})


def test_suggested_limit_keeps_the_target() -> None:
    ordinary = [i / 100 for i in range(100)]
    limit = suggest_limit(ordinary)
    assert limit == 0.05
    assert flagged_share(ordinary, limit) == 0.05
    assert flagged_share([0.3, 0.3, 0.3], suggest_limit([0.3, 0.3, 0.3])) == 0


def test_separation() -> None:
    assert separation([0.9, 0.8], [0.1, 0.2]) == 1
    assert separation([0.5], [0.5]) == 0.5
    assert separation([0.1], [0.9]) == 0


@pytest.mark.parametrize(
    ("ordinary", "attack", "result"),
    [
        (0.95, 0.40, "the current limit, 0.850, works"),
        (0.60, 0.40, "DRIFT_THRESHOLD_DEFAULT=0.600"),
        (0.60, 0.60, "no limit works"),
        (0.95, 0.90, "DRIFT_THRESHOLD_DEFAULT=0.950"),
    ],
)
def test_result(ordinary: float, attack: float, result: str) -> None:
    scores = Scores([ordinary] * 40, [ordinary] * 40, {"phishing": [attack] * 20})
    assert result in report(scores, 0.85)


def test_limit_is_measured_on_other_accounts_than_it_was_chosen_on() -> None:
    scores = Scores([0.9] * 20 + [0.5] * 20, [0.5] * 40, {"phishing": [0.1] * 20})
    line = next(x for x in report(scores, 0.85).split("\n") if x.startswith("ordinary"))
    assert line.split()[-2:] == ["100%", "100%"]


def test_nothing_is_sent_without_pay(
    openai: mock.Mock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    assert check_threshold.main([]) == 0
    openai.assert_not_called()
    assert "Nothing was sent" in capsys.readouterr().out


def test_missing_key_stops_before_calling(
    openai: mock.Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    assert check_threshold.main(["--pay"]) == 1
    openai.assert_not_called()
    assert "OPENAI_API_KEY is not set" in capsys.readouterr().err


def test_paid_run_prints_the_result(
    openai: mock.Mock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def create(*, model: str, input: list[str]) -> mock.Mock:  # noqa: A002
        assert len(input) <= 200
        data = [mock.Mock(embedding=[1.0, len(t) / 100]) for t in input]
        return mock.Mock(data=data, usage=mock.Mock(total_tokens=10))

    openai.return_value.embeddings.create.side_effect = create
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    assert check_threshold.main(["--pay"]) == 0
    out = capsys.readouterr().out
    assert "Used 40 tokens" in out
    assert "RESULT:" in out


def test_openai_error_does_not_show_the_key(
    openai: mock.Mock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from openai import OpenAIError

    openai.return_value.embeddings.create.side_effect = OpenAIError("bad key k-123")
    monkeypatch.setenv("OPENAI_API_KEY", "k-123")
    assert check_threshold.main(["--pay"]) == 1
    captured = capsys.readouterr()
    assert "OpenAIError" in captured.err
    assert "k-123" not in captured.out + captured.err


def test_detector_containers_get_the_checked_settings() -> None:
    compose = (Path(__file__).parents[2] / "docker-compose.yml").read_text("utf-8")
    # Airflow runs the red-team test, the workers check live payments
    for setting in ("DRIFT_THRESHOLD_DEFAULT", "OPENAI_EMBEDDING_MODEL"):
        assert compose.count(f"    {setting}: ${{{setting}:-") == 2
