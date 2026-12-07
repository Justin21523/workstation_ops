from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import select

from h3_studio.db.models import OperatorAudit

router = APIRouter(prefix="/audit", tags=["audit"])


class OperatorAuditResponse(BaseModel):
    id: str
    action: str
    source: str
    actor_id: str | None
    resource_type: str
    resource_id: str | None
    outcome: str
    detail: dict[str, object]
    created_at: datetime


@router.get("/operators", response_model=list[OperatorAuditResponse])
def operator_audit(
    request: Request,
    limit: int = 50,
    resource_type: str | None = None,
    resource_id: str | None = None,
) -> list[OperatorAuditResponse]:
    bounded_limit = max(1, min(limit, 200))
    with request.app.state.session_factory() as session:
        query = select(OperatorAudit).order_by(OperatorAudit.created_at.desc())
        if resource_type:
            query = query.where(OperatorAudit.resource_type == resource_type)
        if resource_id:
            query = query.where(OperatorAudit.resource_id == resource_id)
        records = session.scalars(query.limit(bounded_limit)).all()
        return [
            OperatorAuditResponse(
                id=str(item.id),
                action=item.action,
                source=item.source,
                actor_id=item.actor_id,
                resource_type=item.resource_type,
                resource_id=item.resource_id,
                outcome=item.outcome,
                detail=dict(item.detail_json or {}),
                created_at=item.created_at,
            )
            for item in records
        ]
