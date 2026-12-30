"""
Small stand-ins for Airflow, Redis and Kafka, so unit tests can run whole DAGs.

Airflow is not a test dependency: it needs its own image (infra/Dockerfile.airflow).
CI also loads every DAG in that image, which covers what this fake cannot.
"""

from __future__ import annotations

import contextlib
import fnmatch
import importlib
import inspect
import json
import sys
import types
import unittest.mock as mock
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest

# ── Airflow ───────────────────────────────────────────────────────────────────


class SkipError(Exception):
    """Stands in for AirflowSkipException."""


class FailError(Exception):
    """Stands in for AirflowFailException, which stops retries."""


@dataclass(eq=False)
class _Call:
    """One task in the DAG. Passed around while wiring, like an Airflow XComArg."""

    task_id: str
    fn: Callable[..., Any]
    args: tuple
    kwargs: dict[str, Any]


@dataclass
class DagRun:
    results: dict[str, Any] = field(default_factory=dict)
    states: dict[str, str] = field(default_factory=dict)
    errors: dict[str, Exception] = field(default_factory=dict)


class FakeDag:
    def __init__(self, options: dict[str, Any]) -> None:
        self.options = options
        self.calls: list[_Call] = []

    def run(
        self, conf: dict[str, Any] | None = None, params: dict[str, Any] | None = None
    ) -> DagRun:
        """Run the tasks in order. Like Airflow, stop after failed upstream tasks."""
        run = DagRun()
        context = {
            "dag_run": types.SimpleNamespace(run_id="test-run", conf=conf or {}),
            "params": {**self.options.get("params", {}), **(params or {})},
        }
        for call in self.calls:
            inputs = [*call.args, *call.kwargs.values()]
            upstream = {run.states[i.task_id] for i in inputs if isinstance(i, _Call)}
            if upstream - {"success"}:
                run.states[call.task_id] = (
                    "skipped" if "skipped" in upstream else "upstream_failed"
                )
                continue

            def value(arg: Any) -> Any:
                return run.results[arg.task_id] if isinstance(arg, _Call) else arg

            args = [value(a) for a in call.args]
            kwargs = {k: value(v) for k, v in call.kwargs.items()}
            parameters = inspect.signature(call.fn).parameters.values()
            if any(p.kind is p.VAR_KEYWORD for p in parameters):
                kwargs.update(context)
            try:
                result = call.fn(*args, **kwargs)
            except SkipError:
                run.states[call.task_id] = "skipped"
            except Exception as exc:
                run.states[call.task_id] = "failed"
                run.errors[call.task_id] = exc
            else:
                # XCom stores JSON, so a result that cannot be stored must fail here too
                run.results[call.task_id] = json.loads(json.dumps(result))
                run.states[call.task_id] = "success"
        return run


class FakeAirflow:
    """Installed in sys.modules by the `airflow` fixture."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.variables: dict[str, str] = {}
        self.connections: dict[str, Any] = {}
        self.trigger_dag = mock.MagicMock()
        self._monkeypatch = monkeypatch
        self._building: FakeDag | None = None
        self._install()

    def load(self, name: str) -> tuple[types.ModuleType, FakeDag]:
        """Import red_team/dags/<name>.py and return the module and its DAG."""
        full_name = f"red_team.dags.{name}"
        self._monkeypatch.delitem(sys.modules, full_name, raising=False)
        module = importlib.import_module(full_name)
        # Registered with monkeypatch so the module does not outlive the fake
        self._monkeypatch.setitem(sys.modules, full_name, module)
        [dag] = [v for v in vars(module).values() if isinstance(v, FakeDag)]
        return module, dag

    def _dag(self, **options: Any) -> Callable:
        def decorator(fn: Callable) -> Callable[[], FakeDag]:
            def build() -> FakeDag:
                self._building = FakeDag(options)
                fn()
                return self._building

            return build

        return decorator

    def _task(self, fn: Callable | None = None, *, task_id: str | None = None) -> Any:
        def decorator(fn: Callable) -> Callable[..., _Call]:
            def call(*args: Any, **kwargs: Any) -> _Call:
                node = _Call(task_id or fn.__name__, fn, args, kwargs)
                self._building.calls.append(node)
                return node

            return call

        return decorator(fn) if fn else decorator

    def _install(self) -> None:
        fake = self

        class Variable:
            id = key = None

            @staticmethod
            def get(key: str, default_var: Any = None) -> Any:
                return fake.variables.get(key, default_var)

            @staticmethod
            def set(key: str, value: str) -> None:
                fake.variables[key] = value

        class BaseHook:
            @staticmethod
            def get_connection(conn_id: str) -> Any:
                return fake.connections[conn_id]

        class Backend:
            @staticmethod
            def get_variable(key: str) -> str | None:
                return fake.variables.get(key)

        @contextlib.contextmanager
        def create_session() -> Iterator[mock.MagicMock]:
            session = mock.MagicMock()
            session.query.return_value.filter.return_value.first.return_value = None
            yield session

        contents: dict[str, dict[str, Any]] = {
            "airflow": {},
            "airflow.api": {},
            "airflow.api.common": {},
            "airflow.api.common.trigger_dag": {"trigger_dag": self.trigger_dag},
            "airflow.configuration": {"ensure_secrets_loaded": lambda: [Backend()]},
            "airflow.decorators": {"dag": self._dag, "task": self._task},
            "airflow.exceptions": {
                "AirflowSkipException": SkipError,
                "AirflowFailException": FailError,
            },
            "airflow.hooks": {},
            "airflow.hooks.base": {"BaseHook": BaseHook},
            "airflow.models": {"Variable": Variable},
            "airflow.utils": {},
            "airflow.utils.dates": {"days_ago": lambda days: days},
            "airflow.utils.session": {"create_session": create_session},
        }
        for name, attributes in contents.items():
            module = types.ModuleType(name)
            module.__path__ = []  # type: ignore[attr-defined] # makes it a package
            vars(module).update(attributes)
            self._monkeypatch.setitem(sys.modules, name, module)


# ── Redis ─────────────────────────────────────────────────────────────────────


class FakeRedis:
    """The commands this project uses. Pipelines run at once; expiry is recorded."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.data: dict[str, Any] = dict(data or {})
        self.ttl: dict[str, int] = {}

    def get(self, key: str) -> Any:
        return self.data.get(key)

    def set(self, key: str, value: Any, ex: int | None = None) -> None:
        self.data[key] = str(value)
        if ex:
            self.ttl[key] = ex

    def setex(self, key: str, ttl: int, value: Any) -> None:
        self.set(key, value, ex=ttl)

    def expire(self, key: str, ttl: int) -> None:
        self.ttl[key] = ttl

    def delete(self, key: str) -> None:
        self.data.pop(key, None)

    def incr(self, key: str) -> None:
        self.data[key] = str(int(self.data.get(key, 0)) + 1)

    def sadd(self, key: str, member: str) -> None:
        self.data.setdefault(key, set()).add(member)

    def smembers(self, key: str) -> set[str]:
        return self.data.get(key, set())

    def scan_iter(self, pattern: str) -> list[str]:
        return [k for k in self.data if fnmatch.fnmatchcase(k, pattern)]

    def pipeline(self) -> FakeRedis:
        return self

    def execute(self) -> None:
        pass


# ── Kafka ─────────────────────────────────────────────────────────────────────


class FakeKafka:
    """A producer that reports delivery on flush, as librdkafka does."""

    def __init__(self, rejected: set[str] | None = None) -> None:
        self.rejected = rejected or set()
        self.sent: list[tuple[str, bytes]] = []
        self._queue: list = []

    def produce(
        self, topic: str, value: bytes, on_delivery: Any = None, **_: Any
    ) -> None:
        self._queue.append((topic, value, on_delivery))

    def poll(self, _timeout: float) -> None:
        pass

    def flush(self, timeout: float | None = None) -> int:
        for topic, value, on_delivery in self._queue:
            error = "Unknown topic" if topic in self.rejected else None
            if error is None:
                self.sent.append((topic, value))
            if on_delivery:
                on_delivery(error, mock.Mock(**{"topic.return_value": topic}))
        self._queue.clear()
        return 0

    def topics(self) -> list[str]:
        return [topic for topic, _ in self.sent]


# ── PostgreSQL ────────────────────────────────────────────────────────────────


def fake_postgres(rows: list | None = None, rowcount: int = 1) -> mock.MagicMock:
    """A psycopg2 connection. `cursor` works both plainly and as `with` block."""
    conn = mock.MagicMock()
    cursor = conn.cursor.return_value
    cursor.__enter__.return_value = cursor
    cursor.fetchall.return_value = rows or []
    cursor.fetchone.return_value = rows[0] if rows else None
    cursor.rowcount = rowcount
    return conn
