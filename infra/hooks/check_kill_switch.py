#!/usr/bin/env python3
"""
CI check for Hard Rule #5: a DAG that generates or injects synthetic data must
call the kill-switch helper. Mentioning RED_TEAM_ENABLED in a comment or
docstring is not enough.

Usage: python infra/hooks/check_kill_switch.py red_team/dags/*.py
"""

import ast
import sys

SYNTHETIC_SOURCES = {
    "AccountTakeoverAgent",
    "LaunderingAgent",
    "PhishingAgent",
    "SyntheticProducer",
    "SyntheticProfileInjector",
    "inject_scenario",
}
KILL_SWITCH_CALLS = {"assert_red_team_enabled", "get_red_team_enabled"}


def _called_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                names.add(node.func.attr)
    return names


def _imported_names(tree: ast.AST) -> set[str]:
    return {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }


def check_source(source: str) -> bool:
    """Return False if a DAG handles synthetic data without the kill switch."""
    tree = ast.parse(source)
    imported = _imported_names(tree)
    is_dag = "dag" in imported
    if not is_dag or not imported & SYNTHETIC_SOURCES:
        return True
    return bool(_called_names(tree) & KILL_SWITCH_CALLS)


def main() -> int:
    failures = []
    for path in sys.argv[1:]:
        with open(path, encoding="utf-8") as f:
            if not check_source(f.read()):
                failures.append(path)
    for path in failures:
        print(f"FAIL: {path} handles synthetic data without the kill switch (Rule #5)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
