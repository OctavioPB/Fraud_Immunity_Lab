"""
auth — JWT Authentication Middleware
=====================================

Validates HS256 JWTs on every request (except exempted paths).
Extracts `tenant_id` from claims and stores the decoded payload on
`request.state.token_payload` for downstream use by route handlers.

Algorithm: HS256 (CLAUDE.md §5: JWT_ALGORITHM=HS256)
Secret: API_SECRET_KEY env var

Exempted paths (no auth required):
  /health, /metrics, /docs, /redoc, /openapi.json

401 Unauthorized:
  - Token missing
  - Token expired
  - Token signature invalid

403 Forbidden:
  - Token valid but missing required `tenant_id` claim
  - Route needs administrator access and the token lacks it (`require_admin`)
"""

import os
import secrets
import time
from collections.abc import Callable

import structlog
from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

log = structlog.get_logger(__name__)

_JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", "HS256")

# Earlier defaults, published in this public repository. Anyone could sign with them.
_PUBLISHED_KEYS: frozenset[str] = frozenset(
    {
        "dev-only-secret-change-in-production",
        "local-dev-secret-change-in-prod",
        "local-dev-secret-key-change-in-prod",
    }
)


def _read_signing_key() -> str | None:
    """Return API_SECRET_KEY, or None if it is missing or was published."""
    key = os.getenv("API_SECRET_KEY", "").strip()
    return None if not key or key in _PUBLISHED_KEYS else key


_CONFIGURED_KEY: str | None = _read_signing_key()

# The random key keeps forged tokens invalid where the startup check does not run
_SECRET_KEY: str = _CONFIGURED_KEY or secrets.token_hex(32)

# A ticket travels in a URL, which may be logged, so it opens the feed and nothing else
ALERT_STREAM_SCOPE = "alerts:stream"

# Allows managing every tenant, not only the one in the token
ADMIN_SCOPE = "tenants:admin"

_EXEMPT_PATHS: frozenset[str] = frozenset(
    {
        "/health",
        "/metrics",
        "/docs",
        "/redoc",
        "/openapi.json",
        "/auth/token",
        "/ws/alerts",
    }
)


def require_signing_key() -> None:
    """Called at startup: a known key would let anyone create an admin token."""
    if _CONFIGURED_KEY is None:
        raise RuntimeError(
            "API_SECRET_KEY is not set, or is an old published default. "
            "Set a private one in .env (openssl rand -hex 32) and start the API again."
        )


def _decode_token(token: str) -> dict:
    """
    Decode and validate a HS256 JWT.

    Raises:
        ValueError: on expired, invalid, or missing claims.
    """
    try:
        import jwt as pyjwt  # type: ignore[import]
    except ImportError as exc:
        raise RuntimeError("PyJWT not installed. Run: pip install PyJWT") from exc

    payload = pyjwt.decode(
        token,
        _SECRET_KEY,
        algorithms=[_JWT_ALGORITHM],
        options={"require": ["sub", "exp", "iat", "tenant_id"]},
    )

    # Explicit expiry check (pyjwt validates this but we log it explicitly)
    if payload.get("exp", 0) < int(time.time()):
        raise ValueError("Token expired")

    if not payload.get("tenant_id"):
        raise ValueError("Missing tenant_id claim")

    return payload


class JWTAuthMiddleware(BaseHTTPMiddleware):
    """
    Starlette middleware that validates JWT Bearer tokens.

    Stores decoded payload at `request.state.token_payload` so route
    handlers can access `tenant_id` and `scopes` without re-decoding.
    """

    def __init__(self, app: ASGIApp, *, enforce: bool = True) -> None:
        super().__init__(app)
        self._enforce = enforce

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if not self._enforce:
            request.state.token_payload = {
                "sub": "dev-user",
                "tenant_id": "default",
                "scopes": ["read", "write", ADMIN_SCOPE],
            }
            return await call_next(request)

        if request.url.path in _EXEMPT_PATHS:
            return await call_next(request)

        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return JSONResponse(
                status_code=401,
                content={
                    "detail": (
                        "Authorization header missing or malformed. "
                        "Expected: Bearer <token>"
                    )
                },
            )

        token = auth_header.removeprefix("Bearer ").strip()

        try:
            payload = _decode_token(token)
        except ValueError as exc:
            log.warning(
                "jwt_validation_failed",
                path=request.url.path,
                reason=str(exc),
            )
            status_code = 403 if "tenant_id" in str(exc) else 401
            return JSONResponse(
                status_code=status_code,
                content={"detail": str(exc)},
            )
        except Exception as exc:
            log.warning(
                "jwt_decode_error",
                path=request.url.path,
                error=str(exc),
            )
            return JSONResponse(
                status_code=401,
                content={"detail": "Invalid or expired token."},
            )

        if ALERT_STREAM_SCOPE in payload.get("scopes", []):
            return JSONResponse(
                status_code=401,
                content={"detail": "An alert feed ticket cannot be used here."},
            )

        request.state.token_payload = payload
        return await call_next(request)


def require_admin(request: Request) -> None:
    """Route dependency: reject callers whose token lacks administrator access."""
    payload = getattr(request.state, "token_payload", None) or {}
    if ADMIN_SCOPE not in payload.get("scopes", []):
        log.warning(
            "admin_access_denied",
            path=request.url.path,
            subject=payload.get("sub"),
            tenant_id=payload.get("tenant_id"),
        )
        raise HTTPException(status_code=403, detail="Administrator access required.")


def create_access_token(
    subject: str,
    tenant_id: str,
    *,
    scopes: list[str] | None = None,
    expires_in_seconds: int = 3600,
) -> str:
    """
    Create a signed HS256 JWT.

    For internal use: seed tokens for testing, Airflow DAG callbacks, etc.
    Production tokens should be issued by the identity provider.
    """
    try:
        import jwt as pyjwt  # type: ignore[import]
    except ImportError as exc:
        raise RuntimeError("PyJWT not installed. Run: pip install PyJWT") from exc

    now = int(time.time())
    payload = {
        "sub": subject,
        "tenant_id": tenant_id,
        "iat": now,
        "exp": now + expires_in_seconds,
        "scopes": scopes or [],
    }
    return pyjwt.encode(payload, _SECRET_KEY, algorithm=_JWT_ALGORITHM)
