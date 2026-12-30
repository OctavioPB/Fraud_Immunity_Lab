"""
Check that every DAG works with the packages in the Airflow image.

DAG tasks import most modules when they run, so a DAG can load and still fail later.
This also imports everything that the DAG files import inside tasks.

    docker compose run --rm -T airflow-scheduler python - < infra/check_airflow_dags.py
"""

import ast
import importlib
import sys
from pathlib import Path

from airflow.configuration import conf
from airflow.models import DagBag

dags_folder = Path(conf.get("core", "dags_folder"))
bag = DagBag(dags_folder, include_examples=False)
errors = {path: str(error).strip() for path, error in bag.import_errors.items()}

modules: set[str] = set()
for path in dags_folder.rglob("*.py"):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
# Clients that the application code imports only when it connects
modules |= {"confluent_kafka", "neo4j", "openai", "pinecone", "psycopg2", "redis"}

for module in sorted(modules):
    try:
        importlib.import_module(module)
    except Exception as exc:  # noqa: BLE001 - report every kind of failure
        errors[module] = f"{type(exc).__name__}: {exc}"

print(f"{len(bag.dags)} DAGs, {len(modules)} modules, {len(errors)} errors")
for name, error in errors.items():
    print(f"\n{name}\n{error}")
sys.exit(1 if errors or not bag.dags else 0)
