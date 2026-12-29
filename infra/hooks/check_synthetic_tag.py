#!/usr/bin/env python3
"""
Pre-commit hook: any Python file in red_team/ or ingestion/producers/
that produces data must include the synthetic tag pattern.
Hard Rule #3 from CLAUDE.md: synthetic data is ALWAYS tagged.
"""

import re
import sys

# audit.py writes records *about* scenarios, not synthetic events
EXEMPT_PREFIXES = ("base_", "conftest", "__init__", "audit.py")

# Calls that write data to Kafka or Pinecone. Mentioning the word "synthetic"
# is not enough to be checked. The tag on real events is also verified in
# tests/unit/test_kafka_injector.py.
WRITE_CALLS = (".produce(", ".upsert(")

# Nothing in the checked folders produces real customer data
TAGGED_FALSE = re.compile(r"""["']synthetic["']\]?\s*[:=]\s*(False|["']false["'])""")


def check_file(path: str) -> bool:
    filename = path.split("/")[-1].split("\\")[-1]
    if any(filename.startswith(p) for p in EXEMPT_PREFIXES):
        return True

    try:
        source = open(path, encoding="utf-8").read()
    except OSError:
        return True

    if TAGGED_FALSE.search(source):
        print(
            f"[synthetic-tag-check] FAIL: {path}\n"
            "  Generated data is marked as not synthetic.\n"
            "  See CLAUDE.md Hard Rule #3."
        )
        return False

    if not any(call in source for call in WRITE_CALLS):
        return True

    if '"synthetic"' not in source and "'synthetic'" not in source:
        print(
            f"[synthetic-tag-check] FAIL: {path}\n"
            "  Files that produce synthetic data must include the tag:\n"
            '  {"synthetic": true, "origin": "red_team"}\n'
            "  See CLAUDE.md Hard Rule #3."
        )
        return False

    return True


def main() -> int:
    files = sys.argv[1:]
    failures = [f for f in files if not check_file(f)]
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
