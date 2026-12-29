"""Single source for the PostgreSQL connection string."""

import os

_DEFAULT_URL = "postgresql://airflow:airflow@localhost:5432/airflow"


def get_database_url() -> str:
    """
    Return the PostgreSQL URL from DATABASE_URL.

    POSTGRESQL_CONNECTION is the deprecated name, still read so that existing
    .env files keep working. Blank values count as unset.
    """
    return (
        os.getenv("DATABASE_URL") or os.getenv("POSTGRESQL_CONNECTION") or _DEFAULT_URL
    )
