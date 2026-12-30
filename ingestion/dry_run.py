"""
Reads SYNTHETIC_INJECTION_DRY_RUN. Only "false" means live: a typo, or a value
such as "1" or "yes", must not send synthetic attacks to Kafka.
"""

import os

import structlog

log = structlog.get_logger(__name__)

DRY_RUN_FLAG = "SYNTHETIC_INJECTION_DRY_RUN"


def parse_dry_run(value: str) -> bool:
    """Return False only for "false" (any case, spaces ignored)."""
    cleaned = value.strip().lower()
    if cleaned not in ("true", "false"):
        log.warning("dry_run_value_not_recognised", value=value, using_dry_run=True)
    return cleaned != "false"


def resolve_dry_run(dry_run: bool | None = None) -> bool:
    """Return the caller's choice, else the env var. An unset env var means live."""
    if dry_run is not None:
        return dry_run
    return parse_dry_run(os.getenv(DRY_RUN_FLAG, "false"))
