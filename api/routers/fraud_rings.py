"""
fraud_rings router — Fraud Ring graph data for the dashboard visualizer.

GET /fraud-rings
    Returns the tenant's detected fraud rings with member tokens and risk scores.
    Responds 503 when Neo4j is unavailable. It never returns sample data, which
    could be mistaken for real detections.

Member IDs returned are PII-tokenized (tok_<hex>) — never raw account numbers.
"""

from functools import lru_cache
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.routers.immunity_score import get_tenant_id
from ml.graph.schema import GraphDB

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/fraud-rings", tags=["Fraud Rings"])


@lru_cache(maxsize=1)
def get_graph_driver() -> Any:  # noqa: ANN401 - the driver is an optional import
    """One shared driver: it is thread-safe, pools connections and reconnects."""
    return GraphDB.get_driver()


# A plain function, so FastAPI runs the blocking query in a worker thread
@router.get(
    "",
    summary="Get detected fraud rings",
    description=(
        "Returns fraud rings detected by the Louvain community detection DAG. "
        "Each ring includes member account tokens (PII-tokenized), risk score, "
        "and detection signals. Used by the dashboard Fraud Ring Visualizer. "
        "Member IDs are tok_<hex32> — never raw PII (Hard Rule #4)."
    ),
    responses={503: {"description": "The graph database is unavailable"}},
)
def get_fraud_rings(
    request: Request,
    driver: Annotated[Any, Depends(get_graph_driver)],  # noqa: ANN401
    limit: Annotated[int, Query(ge=1, le=100, description="Max rings to return")] = 20,
) -> dict[str, Any]:
    tenant_id = get_tenant_id(request)
    try:
        rows = GraphDB.run_query(
            driver,
            GraphDB.load_query("get_fraud_rings.cypher"),
            {
                "tenant_id": tenant_id,
                "min_risk_score": 0.0,
                "since_ms": 0,
                "limit": limit,
            },
        )
    except Exception as exc:
        log.error("fraud_rings_query_failed", tenant_id=tenant_id, error=str(exc))
        raise HTTPException(
            status_code=503, detail="Fraud ring data is unavailable"
        ) from exc

    rings = [
        {
            "ring_id": row["ring_id"],
            "risk_score": float(row["risk_score"]),
            "synthetic": bool(row["synthetic"]),
            "detected_at_ms": int(row["detected_at"]),
            "signals": list(row["signals"] or []),
            "member_ids": list(row["member_ids"]),
        }
        for row in rows
    ]
    log.info("fraud_rings_fetched", tenant_id=tenant_id, count=len(rings))
    return {"tenant_id": tenant_id, "rings": rings, "count": len(rings)}
