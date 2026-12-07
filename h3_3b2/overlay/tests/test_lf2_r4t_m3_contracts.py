from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from h3_studio.db.models import (
    Episode,
    ProductionCommand,
    ProductionCommandStageEvent,
    Project,
)
from h3_studio.production.continuous_production import (
    _set_command_stage,
    recover_production_commands,
)
from h3_studio.production.stages import ProductionStage, canonical_stage, touch_command, utcnow


def _command(session, *, status: str = "RUNNING") -> ProductionCommand:
    project = Project(name="M3", slug=f"m3-{uuid.uuid4()}")
    episode = Episode(project=project, episode_number=1, title="M3 acceptance")
    session.add_all([project, episode])
    session.flush()
    command = ProductionCommand(
        project_id=project.id,
        episode_id=episode.id,
        command_type="GENERATE_NEXT",
        idempotency_key=f"m3-{uuid.uuid4()}",
        source="TEST",
        status=status,
        retryable=True,
    )
    session.add(command)
    session.flush()
    return command


def test_stage_aliases_are_normalized_at_durable_boundary(session) -> None:
    command = _command(session)
    touch_command(session, command, stage="BUILD_STORY_PACKET")
    session.commit()
    assert command.current_stage == ProductionStage.STORY_PACKET_BUILT.value
    event = session.scalar(
        select(ProductionCommandStageEvent).where(
            ProductionCommandStageEvent.command_id == command.id
        )
    )
    assert event is not None
    assert event.stage == ProductionStage.STORY_PACKET_BUILT.value
    assert canonical_stage("RENDER_SUBMITTED") == ProductionStage.RENDERING.value


def test_command_heartbeat_and_stale_recovery_are_durable(session) -> None:
    command = _command(session)
    touch_command(
        session,
        command,
        stage=ProductionStage.RENDERING,
        checkpoint={"prompt_id": "existing-prompt"},
    )
    command.heartbeat_at = utcnow() - timedelta(hours=1)
    session.commit()

    assert recover_production_commands(session, lease_timeout_sec=60) == 1
    session.refresh(command)
    assert command.status == "RECOVERABLE"
    assert command.current_stage == ProductionStage.RECOVERABLE.value
    assert command.retryable is True
    assert command.retry_strategy == "RESUME_CHECKPOINT"
    assert command.error_code == "PRODUCTION_COMMAND_STALE"
    assert command.checkpoint_json["prompt_id"] == "existing-prompt"


def test_m3_acceptance_matrix_is_checked_in() -> None:
    document = Path(__file__).parents[2] / "docs" / "LF2-R4T-F7-M3_ACCEPTANCE_MATRIX.md"
    text = document.read_text(encoding="utf-8")
    for scenario in ("A1", "A3", "A7", "A8", "A9", "A10", "A15"):
        assert scenario in text


def test_stage_update_records_checkpoint_and_heartbeat(session) -> None:
    command = _command(session)
    session.commit()
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    _set_command_stage(
        factory,
        command.idempotency_key,
        "SUBMIT_RENDER",
        checkpoint={"api_prompt_sha256": "a" * 64},
    )
    session.expire_all()
    refreshed = session.get(ProductionCommand, command.id)
    assert refreshed is not None
    assert refreshed.current_stage == ProductionStage.SUBMITTING.value
    assert refreshed.heartbeat_at is not None
    assert refreshed.checkpoint_json["api_prompt_sha256"] == "a" * 64
