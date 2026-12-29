"""
Unit tests for red_team/dags/shared/dag_utils.py.

Verifies kill-switch logic, budget cap reading, and connection fallbacks
all without requiring a running Airflow instance.
"""

import sys
import types
import unittest.mock as mock

import pytest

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


class TestAirflowVariableFailure:
    @pytest.mark.parametrize(
        ("name", "read"),
        [
            ("RED_TEAM_ENABLED", get_red_team_enabled),
            ("SYNTHETIC_INJECTION_DRY_RUN", is_dry_run),
        ],
    )
    def test_failed_read_is_logged_and_uses_env(
        self, monkeypatch: pytest.MonkeyPatch, name, read
    ) -> None:
        variable = mock.Mock()
        variable.get.side_effect = ConnectionError("metadata database down")
        models = types.SimpleNamespace(Variable=variable)
        monkeypatch.setitem(sys.modules, "airflow", types.SimpleNamespace())
        monkeypatch.setitem(sys.modules, "airflow.models", models)
        monkeypatch.setenv(name, "true")

        with mock.patch("red_team.dags.shared.dag_utils.logger") as logger:
            assert read() is True

        assert logger.warning.call_args.kwargs["variable"] == name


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
