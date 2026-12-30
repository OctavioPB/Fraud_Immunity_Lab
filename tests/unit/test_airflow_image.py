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


def test_airflow_has_no_published_login() -> None:
    compose = yaml.safe_load((_ROOT / "docker-compose.yml").read_text("utf-8"))
    init = compose["services"]["airflow-init"]
    # Empty by default, and the init script refuses an empty value
    assert init["environment"]["AIRFLOW_PASSWORD"] == "${AIRFLOW_PASSWORD:-}"
    web = compose["services"]["airflow-webserver"]
    key = "AIRFLOW__WEBSERVER__SECRET_KEY"
    assert web["environment"][key] == f"${{{key}:-}}"
    assert "AIRFLOW_PASSWORD" not in web["environment"]
    assert all(port.startswith("127.0.0.1:") for port in web["ports"])
    for name in ("airflow-webserver", "airflow-scheduler"):
        needs = compose["services"][name]["depends_on"]["airflow-init"]
        assert needs["condition"] == "service_completed_successfully"
