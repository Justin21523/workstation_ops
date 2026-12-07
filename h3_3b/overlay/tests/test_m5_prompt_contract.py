from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Clip, Episode, NotificationEvent, Project
from h3_studio.db.session import create_session_factory
from h3_studio.domain.enums import ClipStatus, ProductionStatus
from h3_studio.main import create_app
from h3_studio.notification_bots import _discord_interaction_allowed
from h3_studio.notification_channels import compact_action_token, verify_action_token
from h3_studio.planning.prompt_master import PromptMaster
from h3_studio.planning.prompt_validator import REQUIRED_BLOCKS
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding


def test_luca_alberto_prompt_is_complete_and_speaker_locked() -> None:
    spec = ClipSpec(
        purpose="test handoff",
        story_intent="Luca asks and Alberto answers.",
        style="cinematic two-shot",
        continuity="Continue from the approved canonical ending.",
        camera="stable medium two-shot",
        actions="Luca turns toward Alberto; Alberto nods.",
        audio="clean isolated dialogue",
        ending_state="Both characters finish with mouths closed.",
        bindings=(
            SpeakerBinding(
                speaker_key="S1",
                subject_index=1,
                character_label="Luca",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
            SpeakerBinding(
                speaker_key="S2",
                subject_index=2,
                character_label="Alberto",
                picture_slot_indexes=(2,),
                audio_slot_index=2,
            ),
        ),
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="S1", text="Are you ready?"),
            DialogueTurn(order=2, speaker_key="S2", text="I am ready."),
        ),
        first_speaker="S1",
        last_speaker="S2",
        silent_head_seconds=0.2,
        silent_tail_seconds=0.2,
    )
    prompt = PromptMaster().format(spec, speaker_audio_tags={"S1": "<Audio 1>", "S2": "<Audio 2>"})
    positions = [prompt.index(block) for block in REQUIRED_BLOCKS]
    assert positions == sorted(positions)
    assert "Luca's own physical mouth closes completely." in prompt
    assert "Alberto's own lips remain CLOSED." in prompt
    assert "<d>[English] Are you ready?</d>" in prompt
    assert "<d>[English] I am ready.</d>" in prompt


def test_telegram_action_token_fits_callback_limit_and_verifies() -> None:
    notification_id = "12345678-1234-5678-1234-567812345678"
    token = compact_action_token("unit-test-secret", notification_id=notification_id, action="ack")
    assert len(token) <= 64
    payload = verify_action_token("unit-test-secret", token)
    assert payload["notification_id"] == notification_id.replace("-", "")
    assert payload["action"] == "ack"


def test_discord_interaction_requires_configured_guild_channel_and_user_or_role() -> None:
    settings = AppSettings(
        environment="test",
        discord_enabled=True,
        discord_guild_id="guild-1",
        discord_channel_id="channel-1",
        discord_interaction_channel_id="channel-1",
        discord_allowed_user_ids=("user-1",),
        notification_action_secret="test-secret",
    )
    data = {
        "guild_id": "guild-1",
        "channel_id": "channel-1",
        "member": {"roles": ["role-unknown"]},
    }
    assert not _discord_interaction_allowed(settings, data, "user-2")
    assert _discord_interaction_allowed(settings, data, "user-1")
    assert not _discord_interaction_allowed(settings, {**data, "channel_id": "other"}, "user-1")

    role_settings = settings.model_copy(
        update={"discord_allowed_user_ids": (), "discord_allowed_role_ids": ("reviewer",)}
    )
    assert _discord_interaction_allowed(
        role_settings,
        {**data, "member": {"roles": ["reviewer"]}},
        "user-2",
    )


def test_assembly_validation_api_rejects_noncanonical_episode(tmp_path: Path) -> None:
    database_path = tmp_path / "assembly.db"
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{database_path}",
        canonical_video_root=tmp_path / "canonical-videos",
        canonical_latent_root=tmp_path / "canonical-latents",
    )
    app = create_app(settings, startup_recovery=_empty_recovery)
    Base.metadata.create_all(app.state.engine)
    with create_session_factory(app.state.engine)() as session:
        project = Project(name="Assembly", slug=f"assembly-{uuid.uuid4().hex[:8]}")
        episode = Episode(
            project=project,
            episode_number=1,
            title="Incomplete",
            target_runtime_sec=10,
            production_status=ProductionStatus.REVIEW_PENDING,
        )
        Clip(episode=episode, clip_index=1, status=ClipStatus.REVIEW_PENDING)
        session.add(project)
        session.commit()
        episode_id = episode.id

    with TestClient(app) as client:
        response = client.post(f"/api/v1/review/episodes/{episode_id}/assembly/validate")
    assert response.status_code == 201
    assert response.json()["status"] == "FAILED"
    assert response.json()["qc_report"]["passed"] is False


async def _empty_recovery(_app: FastAPI):
    from h3_studio.production.candidate_recovery import RecoverySummary

    return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())


def test_notification_ack_is_audited(tmp_path: Path) -> None:
    database_path = tmp_path / "notification-audit.db"
    settings = AppSettings(
        environment="test", project_root=tmp_path, database_url=f"sqlite:///{database_path}"
    )
    app = create_app(settings, startup_recovery=_empty_recovery)
    Base.metadata.create_all(app.state.engine)
    with create_session_factory(app.state.engine)() as session:
        event = NotificationEvent(
            event_key=f"audit-{uuid.uuid4().hex}",
            event_type="REVIEW",
            severity="INFO",
            title="Review",
            body="Review candidate",
            target_json={},
            channels_json=["discord"],
            delivery_json={},
        )
        session.add(event)
        session.commit()
        notification_id = event.id

    with TestClient(app) as client:
        response = client.post(f"/api/v1/notifications/{notification_id}/ack")
        audit = client.get(f"/api/v1/notifications/{notification_id}/audit")
    assert response.status_code == 200
    assert audit.status_code == 200
    assert audit.json()[0]["source"] == "DESKTOP"
    assert audit.json()[0]["outcome"] == "acknowledged"
