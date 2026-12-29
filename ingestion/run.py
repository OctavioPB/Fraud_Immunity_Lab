"""
Entry point for the long-running Kafka consumers.

Usage:
    python -m ingestion.run transactions | logins | devices | graph | alerts

Each consumer runs in its own process (one docker-compose service each).
SIGTERM is handled like Ctrl+C, so `docker compose stop` closes cleanly.
"""

import argparse
import signal
from collections.abc import Callable
from types import FrameType

import structlog

logger = structlog.get_logger(__name__)


def _run_transactions() -> None:
    from ingestion.consumers.transaction_consumer import TransactionConsumer

    TransactionConsumer().run()


def _run_logins() -> None:
    from ingestion.consumers.login_consumer import LoginConsumer

    LoginConsumer().run()


def _run_devices() -> None:
    from ingestion.consumers.device_consumer import DeviceConsumer

    DeviceConsumer().run()


def _run_graph() -> None:
    from ml.graph.graph_ingestion import GraphIngestionConsumer

    GraphIngestionConsumer().run()


def _run_alerts() -> None:
    from ingestion.consumers.alert_consumer import AlertConsumer

    AlertConsumer().run()


CONSUMERS: dict[str, Callable[[], None]] = {
    "transactions": _run_transactions,
    "logins": _run_logins,
    "devices": _run_devices,
    "graph": _run_graph,
    "alerts": _run_alerts,
}


def _on_sigterm(_signum: int, _frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one Kafka consumer.")
    parser.add_argument("consumer", choices=sorted(CONSUMERS))
    args = parser.parse_args(argv)

    signal.signal(signal.SIGTERM, _on_sigterm)
    try:
        CONSUMERS[args.consumer]()
    except KeyboardInterrupt:
        logger.info("consumer_shutdown_requested", consumer=args.consumer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
