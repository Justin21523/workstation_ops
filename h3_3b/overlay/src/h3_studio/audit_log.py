from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from h3_studio.db.models import OperatorAudit


def record_operator_audit(
    session: Session,
    *,
    action: str,
    source: str,
    actor_id: str | None,
    resource_type: str,
    resource_id: str | None,
    outcome: str,
    detail: dict[str, Any] | None = None,
) -> OperatorAudit:
    item = OperatorAudit(
        id=uuid.uuid4(),
        action=action,
        source=source,
        actor_id=actor_id,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        detail_json=detail or {},
    )
    session.add(item)
    return item
