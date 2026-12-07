from __future__ import annotations

import asyncio
from datetime import datetime

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select

from h3_studio.db.models import Candidate, NotificationEvent, OperatorAudit

router = APIRouter(tags=["events"])


def _revision(websocket: WebSocket) -> str:
    with websocket.app.state.session_factory() as session:
        values = [
            session.scalar(select(func.max(NotificationEvent.created_at))),
            session.scalar(select(func.max(OperatorAudit.created_at))),
            session.scalar(select(func.max(Candidate.updated_at))),
        ]
    timestamps = [value.isoformat() for value in values if isinstance(value, datetime)]
    return max(timestamps, default="none")


@router.websocket("/events")
async def events(websocket: WebSocket) -> None:
    await websocket.accept()
    last_revision: str | None = None
    try:
        while True:
            revision = _revision(websocket)
            if revision != last_revision:
                await websocket.send_json({"type": "state_changed", "revision": revision})
                last_revision = revision
            await asyncio.sleep(1)
    except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
        return
