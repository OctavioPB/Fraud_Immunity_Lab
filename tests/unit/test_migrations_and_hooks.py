"""Unit tests for database settings, migration discovery and the kill-switch check."""

import importlib.util
import re
import socket
from pathlib import Path

import pytest

from api.db.connection import get_database_url
from api.db.migrate import MIGRATIONS_DIR, discover

_ROOT = Path(__file__).parents[2]
_spec = importlib.util.spec_from_file_location(
    "check_kill_switch", _ROOT / "infra/hooks/check_kill_switch.py"
)
_hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_hook)


def test_database_url_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("POSTGRESQL_CONNECTION", "postgresql://old")
    assert get_database_url() == "postgresql://old"
    monkeypatch.setenv("DATABASE_URL", "postgresql://new")
    assert get_database_url() == "postgresql://new"


def test_every_table_used_by_the_api_has_a_migration() -> None:
    sql = " ".join(p.read_text(encoding="utf-8") for _, p in discover(MIGRATIONS_DIR))
    created = set(re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+)", sql))
    code = " ".join(
        p.read_text(encoding="utf-8")
        for folder in ("routers", "services")
        for p in (_ROOT / "api" / folder).glob("*.py")
    )
    used = set(re.findall(r"(?:INSERT INTO|DELETE FROM|UPDATE) (\w+)", code))
    assert {"immunity_score_history", "tenants"} <= used
    assert used <= created


@pytest.mark.parametrize("names", [["1_bad.sql"], ["0001_a.sql", "0001_b.sql"]])
def test_bad_migration_names_are_rejected(tmp_path: Path, names: list[str]) -> None:
    for name in names:
        (tmp_path / name).write_text("SELECT 1")
    with pytest.raises(ValueError, match="migration"):
        discover(tmp_path)


_DAG = "from airflow.decorators import dag\nfrom x import inject_scenario\n"


def test_kill_switch_check_needs_a_call_not_a_mention() -> None:
    assert not _hook.check_source(_DAG + "# RED_TEAM_ENABLED\n")
    assert _hook.check_source(_DAG + "assert_red_team_enabled()\n")
    assert _hook.check_source("from airflow.decorators import dag\n")


def test_all_repository_dags_pass_the_kill_switch_check() -> None:
    for path in (_ROOT / "red_team/dags").rglob("*.py"):
        assert _hook.check_source(path.read_text(encoding="utf-8")), path


def test_network_is_blocked() -> None:
    with pytest.raises(OSError, match="blocked in unit tests"):
        socket.create_connection(("api.openai.com", 443), timeout=1)
