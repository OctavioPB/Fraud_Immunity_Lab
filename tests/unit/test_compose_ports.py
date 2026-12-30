"""Services without a private login must not be reachable from the network."""

from pathlib import Path

import yaml

_COMPOSE = Path(__file__).parents[2] / "docker-compose.yml"
_OPEN = {"api", "dashboard"}  # these need a login


def test_only_the_api_and_dashboard_are_open_to_the_network() -> None:
    services = yaml.safe_load(_COMPOSE.read_text("utf-8"))["services"]
    exposed = {
        name
        for name, service in services.items()
        for port in service.get("ports", [])
        if not str(port).startswith("127.0.0.1:")
    }
    assert exposed == _OPEN
