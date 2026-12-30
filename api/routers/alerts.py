"""
alerts router — real-time detection alert feed.

POST /ws/ticket
    Exchanges the caller's login for a ticket that is valid for 60 seconds.
    Browsers cannot send an Authorization header when opening a WebSocket.

WS /ws/alerts?ticket=<ticket>
    Sends {"type": "ready"}, then recent alerts, then new ones as they arrive.
    Alerts come from the Redis stream `alerts:{tenant_id}`, which is filled by
    ingestion/consumers/alert_consumer.py. The tenant comes from the ticket.

When Redis is unavailable the socket closes with code 1013 (try again later).
The feed never invents alerts.
"""

import asyncio
import os

import redis.asyncio as redis
import structlog
from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from redis.exceptions import RedisError

from api.middleware.auth import (
    ALERT_STREAM_SCOPE,
    _decode_token,
    create_access_token,
)
from api.routers.immunity_score import get_tenant_id

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/ws", tags=["Alerts"])

_TICKET_SECONDS = 60
_HISTORY = 50
_BLOCK_MS = 15_000
_CLOSE_UNAUTHORIZED = 1008
_CLOSE_UNAVAILABLE = 1013


@router.post("/ticket", summary="Get a short-lived ticket for the alert feed")
def create_ticket(request: Request) -> dict[str, str]:
    ticket = create_access_token(
        subject="alert-feed",
        tenant_id=get_tenant_id(request),
        scopes=[ALERT_STREAM_SCOPE],
        expires_in_seconds=_TICKET_SECONDS,
    )
    return {"ticket": ticket}


def _tenant_from_ticket(ticket: str | None) -> str | None:
    """Return the ticket's tenant, or None when the ticket is not acceptable."""
    if os.getenv("JWT_AUTH_ENABLED", "true").strip().lower() != "true":
        return "default"  # local development, same as JWTAuthMiddleware
    try:
        payload = _decode_token(ticket or "")
    except Exception as exc:
        log.warning("alert_ws_ticket_rejected", reason=type(exc).__name__)
        return None
    if ALERT_STREAM_SCOPE not in payload.get("scopes", []):
        log.warning("alert_ws_ticket_rejected", reason="missing scope")
        return None
    return payload["tenant_id"]


@router.websocket("/alerts")
async def alert_feed(websocket: WebSocket, ticket: str | None = None) -> None:
    tenant_id = _tenant_from_ticket(ticket)
    if tenant_id is None:
        await websocket.close(code=_CLOSE_UNAUTHORIZED)
        return

    await websocket.accept()
    log.info("alert_ws_connected", tenant_id=tenant_id)

    # Sending alone does not notice a closed browser tab while no alerts arrive
    tasks = {
        asyncio.create_task(_stream(websocket, tenant_id)),
        asyncio.create_task(_until_disconnected(websocket)),
    }
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)

    error = next((task.exception() for task in done if task.exception()), None)
    if isinstance(error, RedisError | OSError):
        log.error("alert_ws_redis_unavailable", tenant_id=tenant_id, error=str(error))
        await websocket.close(code=_CLOSE_UNAVAILABLE)
    elif error is not None and not isinstance(error, WebSocketDisconnect):
        raise error
    log.info("alert_ws_disconnected", tenant_id=tenant_id)


async def _stream(websocket: WebSocket, tenant_id: str) -> None:
    key = f"alerts:{tenant_id}"
    client = redis.from_url(
        os.getenv("REDIS_URL", "redis://localhost:6379/0"),
        decode_responses=True,
        socket_connect_timeout=5,  # "localhost" on Windows needs over 2 s
    )
    async with client:
        recent = await client.xrevrange(key, count=_HISTORY)
        await websocket.send_json({"type": "ready"})
        last_id = "0-0"
        entries = list(reversed(recent))
        while True:
            for entry_id, fields in entries:
                await websocket.send_text(fields["data"])
                last_id = entry_id
            reply = await client.xread({key: last_id}, block=_BLOCK_MS)
            entries = reply[0][1] if reply else []


async def _until_disconnected(websocket: WebSocket) -> None:
    """Messages from the client are ignored: this feed only sends."""
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass
