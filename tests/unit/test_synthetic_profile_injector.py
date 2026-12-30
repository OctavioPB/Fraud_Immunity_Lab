"""Unit tests for ml/embeddings/synthetic_profile_injector.py."""

import unittest.mock as mock

from ml.embeddings.synthetic_profile_injector import SyntheticProfileInjector

_SCENARIO = {"scenario_id": "sid", "attack_type": "phishing", "complexity": "high"}


def test_dry_run_does_not_embed_or_upsert() -> None:
    injector = SyntheticProfileInjector(dry_run=True)
    with (
        mock.patch.object(injector, "_embed") as embed,
        mock.patch.object(injector, "_get_index") as get_index,
    ):
        result = injector.inject_scenario_profile(_SCENARIO)
    embed.assert_not_called()
    get_index.assert_not_called()
    assert result.dry_run is True
    assert result.upserted is False


def test_live_upserts_the_vector_with_the_synthetic_tag() -> None:
    injector = SyntheticProfileInjector(dry_run=False)
    with (
        mock.patch.object(injector, "_embed", return_value=[0.1]),
        mock.patch.object(injector, "_get_index") as get_index,
    ):
        result = injector.inject_scenario_profile(_SCENARIO)
    ((vector_id, vector, metadata),) = get_index.return_value.upsert.call_args.kwargs[
        "vectors"
    ]
    assert (vector_id, vector) == ("synthetic_sid", [0.1])
    assert metadata["synthetic"] == "true"
    assert result.upserted is True
