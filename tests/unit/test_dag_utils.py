"""
Unit tests for red_team/dags/shared/dag_utils.py.

Verifies kill-switch logic, budget cap reading, and connection fallbacks
all without requiring a running Airflow instance.
"""

import sys
import unittest.mock as mock

import pytest

from ingestion.dry_run import resolve_dry_run
from ingestion.producers.synthetic_producer import SyntheticProducer
from ml.embeddings.profile_builder import ProfileBuilder
from ml.embeddings.synthetic_profile_injector import SyntheticProfileInjector
from red_team.agents.audit import AuditProducer
from red_team.dags.shared.dag_utils import (
    assert_red_team_enabled,
    get_budget_cap_usd,
    get_detection_recall_threshold,
    get_red_team_enabled,
    is_dry_run,
    post_webhook,
)


class TestGetRedTeamEnabled:
    def test_false_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RED_TEAM_ENABLED", "false")
        assert get_red_team_enabled() is False

    def test_true_when_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RED_TEAM_ENABLED", "true")
        assert get_red_team_enabled() is True

    def test_case_insensitive(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RED_TEAM_ENABLED", "TRUE")
        assert get_red_team_enabled() is True

    def test_whitespace_stripped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RED_TEAM_ENABLED", "  true  ")
        assert get_red_team_enabled() is True

    def test_any_other_value_is_false(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for val in ("1", "yes", "on", "enabled", ""):
            monkeypatch.setenv("RED_TEAM_ENABLED", val)
            assert get_red_team_enabled() is False, f"Expected False for '{val}'"


class TestAssertRedTeamEnabled:
    def test_raises_when_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RED_TEAM_ENABLED", "false")
        with pytest.raises(Exception, match="RED_TEAM_ENABLED"):
            assert_red_team_enabled()

    def test_passes_when_enabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RED_TEAM_ENABLED", "true")
        assert_red_team_enabled()  # must not raise

    def test_raises_airflow_skip_when_airflow_available(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("RED_TEAM_ENABLED", "false")
        try:
            from airflow.exceptions import AirflowSkipException

            with pytest.raises(AirflowSkipException):
                assert_red_team_enabled()
        except ImportError:
            pytest.skip("Airflow not installed — skip AirflowSkipException variant")


class TestGetBudgetCap:
    def test_default_budget(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AGENT_BUDGET_USD_PER_SESSION", raising=False)
        cap = get_budget_cap_usd()
        assert cap == 5.0

    def test_env_var_respected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AGENT_BUDGET_USD_PER_SESSION", "12.50")
        assert get_budget_cap_usd() == 12.50

    def test_returns_float(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AGENT_BUDGET_USD_PER_SESSION", "3")
        assert isinstance(get_budget_cap_usd(), float)


class TestGetRecallThreshold:
    def test_default_threshold(self) -> None:
        threshold = get_detection_recall_threshold()
        assert 0.0 < threshold <= 1.0

    def test_default_is_ninety_percent(self) -> None:
        assert get_detection_recall_threshold() == pytest.approx(0.90)


class TestIsDryRun:
    def test_false_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("SYNTHETIC_INJECTION_DRY_RUN", "false")
        assert is_dry_run() is False

    def test_true_when_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("SYNTHETIC_INJECTION_DRY_RUN", "true")
        assert is_dry_run() is True


class TestDryRunValues:
    """Only "false" may send events live. Every reader shares the same rule."""

    @pytest.mark.parametrize("value", ["1", "yes", "on", "ture", "", "0", " TRUE "])
    def test_anything_else_is_dry(
        self, monkeypatch: pytest.MonkeyPatch, value: str
    ) -> None:
        monkeypatch.setenv("SYNTHETIC_INJECTION_DRY_RUN", value)
        assert is_dry_run() is True
        assert SyntheticProducer()._dry_run is True
        assert AuditProducer()._dry_run is True
        assert ProfileBuilder()._dry_run is True
        assert SyntheticProfileInjector()._dry_run is True
        with mock.patch(_READ, return_value=value):
            assert is_dry_run() is True

    @pytest.mark.parametrize("value", ["false", " False "])
    def test_false_is_live(self, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
        monkeypatch.setenv("SYNTHETIC_INJECTION_DRY_RUN", value)
        assert is_dry_run() is False
        assert resolve_dry_run() is False

    def test_unset_is_live(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("SYNTHETIC_INJECTION_DRY_RUN")
        assert is_dry_run() is False


_READ = "red_team.dags.shared.dag_utils._read_airflow_variable"


class TestUnreadableFlags:
    """An outage must never start attacks or turn a dry run into a live one."""

    def test_red_team_is_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RED_TEAM_ENABLED", "true")
        with mock.patch(_READ, side_effect=ConnectionError("database down")):
            assert get_red_team_enabled() is False

    def test_dry_run_is_on(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("SYNTHETIC_INJECTION_DRY_RUN", "false")
        with mock.patch(_READ, side_effect=ConnectionError("database down")):
            assert is_dry_run() is True

    def test_airflow_value_beats_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RED_TEAM_ENABLED", "true")
        with mock.patch(_READ, return_value="false"):
            assert get_red_team_enabled() is False

    def test_failing_backend_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        backend = mock.Mock()
        backend.get_variable.side_effect = ConnectionError("database down")
        for name in ("airflow", "airflow.models", "airflow.utils.session"):
            monkeypatch.setitem(sys.modules, name, mock.MagicMock())
        config = mock.Mock(ensure_secrets_loaded=lambda: [backend])
        monkeypatch.setitem(sys.modules, "airflow.configuration", config)
        monkeypatch.setenv("RED_TEAM_ENABLED", "true")
        assert get_red_team_enabled() is False


class TestPostWebhook:
    def test_rejects_non_http_url(self) -> None:
        with (
            mock.patch("urllib.request.urlopen") as urlopen,
            pytest.raises(ValueError, match="http"),
        ):
            post_webhook("file:///etc/passwd", {"text": "hi"})
        urlopen.assert_not_called()

    def test_posts_json(self) -> None:
        with mock.patch("urllib.request.urlopen") as urlopen:
            post_webhook("https://hooks.example.com/x", {"text": "hi"})
        request = urlopen.call_args.args[0]
        assert request.get_method() == "POST"
        assert request.data == b'{"text": "hi"}'
