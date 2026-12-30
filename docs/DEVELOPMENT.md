# Testing

> Technical reference for [Fraud Immunity Lab](../README.md).

## Testing

```bash
# Unit tests (fast, no external services)
pytest tests/unit/ -v

# Integration tests (requires running stack)
pytest tests/integration/ -v -m integration

# Red-team validation (critical build gate)
pytest tests/red_team/ -v -m red_team
```

The red-team test suite is a build gate: synthetic fraud injected in dry-run mode **must** be flagged by the detection layer. A failing red-team test means the system's core contract is broken.
