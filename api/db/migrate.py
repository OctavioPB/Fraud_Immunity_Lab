"""
Apply pending SQL migrations.

Usage:
    python -m api.db.migrate

Files in `migrations/` named NNNN_description.sql run once each, in order.
Never edit a migration that has been applied: add a new one.
"""

import re
from pathlib import Path
from typing import Any

import structlog

from api.db.connection import get_database_url

log = structlog.get_logger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_NAME_PATTERN = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
_LOCK_ID = 7_214_001  # arbitrary; stops two processes migrating at once


def discover(directory: Path = MIGRATIONS_DIR) -> list[tuple[str, Path]]:
    """Return (version, path) pairs in order. Rejects bad or duplicate names."""
    found: dict[str, Path] = {}
    for path in sorted(directory.glob("*.sql")):
        match = _NAME_PATTERN.match(path.name)
        if match is None:
            raise ValueError(f"Invalid migration name: {path.name}")
        version = match.group(1)
        if version in found:
            raise ValueError(f"Duplicate migration version: {version}")
        found[version] = path
    return sorted(found.items())


def migrate(conn: Any, directory: Path = MIGRATIONS_DIR) -> list[str]:  # noqa: ANN401
    """Apply pending migrations in one transaction; return versions applied."""
    applied_now: list[str] = []
    with conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_ID,))
        cur.execute(
            "CREATE TABLE IF NOT EXISTS fil_schema_migrations ("
            "version VARCHAR(4) PRIMARY KEY, "
            "applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        cur.execute("SELECT version FROM fil_schema_migrations")
        done = {row[0] for row in cur.fetchall()}
        for version, path in discover(directory):
            if version in done:
                continue
            cur.execute(path.read_text(encoding="utf-8"))
            cur.execute(
                "INSERT INTO fil_schema_migrations (version) VALUES (%s)", (version,)
            )
            applied_now.append(version)
            log.info("migration_applied", version=version, file=path.name)
    return applied_now


def main() -> int:
    import psycopg2

    conn = psycopg2.connect(get_database_url())
    try:
        applied = migrate(conn)
    finally:
        conn.close()
    log.info("migrations_complete", applied=applied)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
