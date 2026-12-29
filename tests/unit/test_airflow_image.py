"""The Airflow image must run the same library versions as the tests."""

from pathlib import Path

import yaml

_ROOT = Path(__file__).parents[2]


def _pins(name: str) -> set[str]:
    lines = (_ROOT / name).read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if "==" in line and line[0] != "#"}


def test_pins_match_requirements() -> None:
    airflow = _pins("requirements-airflow.txt")
    assert airflow
    assert airflow <= _pins("requirements.txt")


def test_airflow_services_can_import_the_project() -> None:
    compose = yaml.safe_load((_ROOT / "docker-compose.yml").read_text("utf-8"))
    for name in ("airflow-init", "airflow-webserver", "airflow-scheduler"):
        mounts = " ".join(compose["services"][name]["volumes"])
        for package in ("red_team", "ml", "api", "ingestion"):
            assert f":/opt/airflow/project/{package}" in mounts, (name, package)
