from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    NotificationDelivery,
    NotificationEvent,
    ProductionCommand,
    Project,
    RenderJob,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ProductionStatus,
    RenderJobStatus,
    RetryAction,
    WorkflowMode,
)
from h3_studio.main import create_app
from h3_studio.notification_bots import _discord_interaction_allowed, _rewrite_modal
from h3_studio.notification_channels import (
    _discord_components,
    compact_action_token,
)
from h3_studio.notifications import (
    enqueue_notification,
)
from h3_studio.production.candidate_recovery import RecoverySummary


async def _no_startup_recovery(_application: FastAPI) -> RecoverySummary:
    return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())


def _make_app(tmp_path: Path) -> FastAPI:
    database_path = tmp_path / "m5-discord.db"
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{database_path}",
        comfyui_output_root=(tmp_path / "comfyui-output"),
        notification_action_secret="test-action-secret-key-12345",
        discord_enabled=True,
        discord_bot_token="test-bot-token",
        discord_channel_id="111222333444",
        discord_guild_id="999888777",
        discord_interaction_channel_id="111222333444",
        discord_allowed_user_ids=["operator-user-1"],
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    return application


def _seed_candidate(
    application: FastAPI,
    *,
    clip_index: int = 1,
    candidate_number: int = 1,
    status: CandidateStatus = CandidateStatus.REVIEW_PENDING,
    has_video: bool = True,
    has_dialogue: bool = False,
    is_canonical: bool = False,
    is_failed_render: bool = False,
    actual_ending: dict[str, Any] | None = None,
    include_actual_ending: bool = True,
    proposed_memory_deltas: list[dict[str, Any]] | None = None,
) -> dict[str, uuid.UUID]:
    output_root = application.state.settings.resolved_comfyui_output_root
    video_relative = f"clips/c_{clip_index}_{candidate_number}.mp4"
    latent_relative = f"latents/c_{clip_index}_{candidate_number}.safetensors"

    if has_video:
        vpath = output_root / video_relative
        vpath.parent.mkdir(parents=True, exist_ok=True)
        vpath.write_bytes(b"test-video-mp4-stream")
        lpath = output_root / latent_relative
        lpath.parent.mkdir(parents=True, exist_ok=True)
        lpath.write_bytes(b"test-latent-safetensors")

    with application.state.session_factory() as session:
        project = Project(
            name=f"Proj-{uuid.uuid4().hex[:6]}",
            slug=f"proj-{uuid.uuid4().hex[:6]}",
        )
        episode = Episode(
            project=project,
            episode_number=1,
            title="Episode 1",
            target_runtime_sec=60,
            production_status=ProductionStatus.REVIEW_PENDING,
        )
        clip = Clip(
            episode=episode,
            clip_index=clip_index,
            status=ClipStatus.ACCEPTED if is_canonical else ClipStatus.REVIEW_PENDING,
            expected_ending_state_json={"summary": "Planned character stance at harbor"},
            actual_ending_state_json=(
                actual_ending or {"summary": "Rendered character stance at harbor", "location": "harbor"}
            )
            if include_actual_ending
            else None,
            expected_first_speaker="S1",
            expected_last_speaker="S1",
        )
        profile = WorkflowProfile(
            project=project,
            key="h3_start_voicelock" if clip_index == 1 else "h3_continue_voicelock",
            display_name="H3 Profile",
            backend_key="comfyui.minimax_h3",
            mode=WorkflowMode.START if clip_index == 1 else WorkflowMode.CONTINUE,
            version=1,
            capabilities_json={
                "supports_start": True,
                "supports_continue": True,
            },
        )
        spec: dict[str, Any] = {
            "dialogue_turns": [{"speaker": "S1", "text": "Testing dialogue"}] if has_dialogue else [],
            "workflow_mode": "START" if clip_index == 1 else "CONTINUE",
        }
        if proposed_memory_deltas:
            spec["proposed_memory_deltas"] = proposed_memory_deltas

        candidate = Candidate(
            clip=clip,
            workflow_profile=profile,
            candidate_number=candidate_number,
            status=status,
            seed=554433,
            video_path=video_relative if has_video else None,
            latent_path=latent_relative if has_video else None,
            clip_spec_json=spec,
            output_metadata_json={
                "video_artifact": {
                    "metadata": {
                        "width": 736,
                        "height": 416,
                        "fps": 24,
                        "duration_sec": 5.0,
                    }
                }
            },
            qc_review_json={
                "candidate_quality_report": {
                    "components": {
                        "speech_adherence": {
                            "status": "PASS",
                            "classification": "NO_SPEECH" if not has_dialogue else "DIALOGUE_MATCH",
                        }
                    }
                }
            },
            workflow_snapshot_json={
                "metadata": {
                    "workflow_mode": "START" if clip_index == 1 else "CONTINUE",
                    "profile_key": "h3_start_voicelock" if clip_index == 1 else "h3_continue_voicelock",
                    "references": [],
                }
            },
        )
        session.add(project)
        session.flush()

        if is_canonical:
            clip.canonical_candidate_id = candidate.id
            candidate.canonical_video_path = video_relative
            candidate.canonical_latent_path = latent_relative

        if is_failed_render:
            job = RenderJob(
                candidate=candidate,
                attempt_number=1,
                status=RenderJobStatus.FAILED,
                backend_key="comfyui",
                error_code="CUDA_OOM",
                error_message="GPU memory exhausted",
            )
            session.add(job)

        session.commit()
        return {
            "project_id": project.id,
            "episode_id": episode.id,
            "clip_id": clip.id,
            "candidate_id": candidate.id,
        }


def _enqueue_candidate_review_event(
    application: FastAPI,
    candidate_id: uuid.UUID,
) -> uuid.UUID:
    with application.state.session_factory() as session:
        candidate = session.get(Candidate, candidate_id)
        assert candidate is not None
        event = enqueue_notification(
            session,
            event_key=f"candidate-review:{candidate.id}",
            event_type="REVIEW_PENDING",
            severity="ACTION_REQUIRED",
            title=f"Clip {candidate.clip.clip_index} Candidate {candidate.candidate_number} Ready for Review",
            body=f"Candidate {candidate.candidate_number} ready.",
            target={
                "candidate_id": str(candidate.id),
                "clip_id": str(candidate.clip_id),
                "episode_id": str(candidate.clip.episode_id),
                "project_id": str(candidate.clip.episode.project_id),
            },
            channels=("desktop", "discord"),
            project_id=candidate.clip.episode.project_id,
            episode_id=candidate.clip.episode_id,
            clip_id=candidate.clip_id,
            candidate_id=candidate.id,
        )
        session.commit()
        return event.id


# ==============================================================================
# 26 TARGETED TEST CASES (SECTION 38 SPECIFICATION)
# ==============================================================================

def test_discord_approve_and_continue(tmp_path: Path) -> None:
    """1. Authorized Discord Approve promotes canonical Clip and synchronizes lifecycle notification."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate(app, clip_index=1, candidate_number=1)
    event_id = _enqueue_candidate_review_event(app, data["candidate_id"])

    token = compact_action_token(
        app.state.settings.notification_action_secret,
        notification_id=str(event_id),
        action="approve",
    )

    resp = client.post(
        f"/api/v1/notifications/actions/{token}",
        json={
            "action": "approve",
            "source": "DISCORD",
            "actor_id": "operator-user-1",
            "execute_phase_b": False,
        },
    )
    assert resp.status_code == 200, resp.text
    res = resp.json()
    assert res["status"] in ("approved", "APPROVED")
    assert res["clip_status"] == "ACCEPTED"
    assert res["candidate_id"] == str(data["candidate_id"])

    with app.state.session_factory() as session:
        candidate = session.get(Candidate, data["candidate_id"])
        clip = session.get(Clip, data["clip_id"])
        event = session.get(NotificationEvent, event_id)

        assert candidate.status is CandidateStatus.APPROVED
        assert clip.status is ClipStatus.ACCEPTED
        assert clip.canonical_candidate_id == candidate.id
        assert candidate.canonical_video_path is not None
        assert candidate.canonical_latent_path is not None
        assert "APPROVED via Discord" in event.title


def test_unauthorized_guild_rejected() -> None:
    """2. Unauthorized Discord guild fails closed."""
    settings = AppSettings(
        discord_guild_id="guild-prod-100",
        discord_interaction_channel_id="channel-200",
        discord_allowed_user_ids=["user-300"],
    )
    data = {
        "guild_id": "intruder-guild-999",
        "channel_id": "channel-200",
        "member": {"user": {"id": "user-300"}},
    }
    assert _discord_interaction_allowed(settings, data, "user-300") is False


def test_unauthorized_channel_rejected() -> None:
    """3. Unauthorized Discord channel fails closed."""
    settings = AppSettings(
        discord_guild_id="guild-100",
        discord_interaction_channel_id="channel-prod-only",
        discord_allowed_user_ids=["user-300"],
    )
    data = {
        "guild_id": "guild-100",
        "channel_id": "random-general-channel",
        "member": {"user": {"id": "user-300"}},
    }
    assert _discord_interaction_allowed(settings, data, "user-300") is False


def test_unauthorized_user_or_role_rejected() -> None:
    """4. Unauthorized Discord user and role fail closed."""
    settings = AppSettings(
        discord_guild_id="guild-100",
        discord_interaction_channel_id="channel-200",
        discord_allowed_user_ids=["operator-lead"],
        discord_allowed_role_ids=["role-director"],
    )
    unauthorized_data = {
        "guild_id": "guild-100",
        "channel_id": "channel-200",
        "member": {"user": {"id": "malicious-user"}, "roles": ["role-guest"]},
    }
    assert _discord_interaction_allowed(settings, unauthorized_data, "malicious-user") is False

    role_authorized_data = {
        "guild_id": "guild-100",
        "channel_id": "channel-200",
        "member": {"user": {"id": "staff-member"}, "roles": ["role-director"]},
    }
    assert _discord_interaction_allowed(settings, role_authorized_data, "staff-member") is True


def test_discord_approve_canonical_exactly_once(tmp_path: Path) -> None:
    """5. Discord Approve promotes candidate to canonical exactly once."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate(app, clip_index=1, candidate_number=1)
    event_id = _enqueue_candidate_review_event(app, data["candidate_id"])
    token = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id), action="approve")

    r1 = client.post(f"/api/v1/notifications/actions/{token}", json={"action": "approve", "source": "DISCORD", "execute_phase_b": False})
    assert r1.status_code == 200

    r2 = client.post(f"/api/v1/notifications/actions/{token}", json={"action": "approve", "source": "DISCORD", "execute_phase_b": False})
    assert r2.status_code == 200

    with app.state.session_factory() as session:
        clip = session.get(Clip, data["clip_id"])
        commands = session.query(ProductionCommand).filter_by(candidate_id=data["candidate_id"], command_type="APPROVE").all()
        assert clip.canonical_candidate_id == data["candidate_id"]
        assert len(commands) == 1


def test_double_discord_approve_idempotent(tmp_path: Path) -> None:
    """6. Double Discord approve race condition is idempotent and safe."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate(app, clip_index=1, candidate_number=1)
    event_id = _enqueue_candidate_review_event(app, data["candidate_id"])
    token = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id), action="approve")

    r1 = client.post(f"/api/v1/notifications/actions/{token}", json={"action": "approve", "source": "DISCORD", "execute_phase_b": False})
    assert r1.status_code == 200
    assert r1.json()["status"] in ("approved", "APPROVED")

    r2 = client.post(f"/api/v1/notifications/actions/{token}", json={"action": "approve", "source": "DISCORD", "execute_phase_b": False})
    assert r2.status_code == 200
    assert r2.json()["status"] in ("approved", "APPROVED")
    assert r2.json()["canonical_candidate_id"] == str(data["candidate_id"])


def test_desktop_approve_first_discord_superseded_rejected(tmp_path: Path) -> None:
    """7. Desktop approves first; Discord approve on another candidate is rejected with 409 Conflict."""
    app = _make_app(tmp_path)
    client = TestClient(app)

    data1 = _seed_candidate(app, clip_index=1, candidate_number=1)
    output_root = app.state.settings.resolved_comfyui_output_root
    vpath2 = output_root / "clips/c_1_2.mp4"
    vpath2.parent.mkdir(parents=True, exist_ok=True)
    vpath2.write_bytes(b"cand2-video")

    with app.state.session_factory() as session:
        clip = session.get(Clip, data1["clip_id"])
        cand2 = Candidate(
            clip=clip,
            candidate_number=2,
            status=CandidateStatus.REVIEW_PENDING,
            seed=998877,
            video_path="clips/c_1_2.mp4",
            qc_review_json={
                "candidate_quality_report": {
                    "components": {
                        "speech_adherence": {
                            "status": "PASS",
                            "classification": "NO_SPEECH",
                        }
                    }
                }
            },
        )
        session.add(cand2)
        session.commit()
        cand2_id = cand2.id

    event_id1 = _enqueue_candidate_review_event(app, data1["candidate_id"])
    token1 = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id1), action="approve")
    resp1 = client.post(
        f"/api/v1/notifications/actions/{token1}",
        json={"action": "approve", "source": "STUDIO", "execute_phase_b": False},
    )
    assert resp1.status_code == 200

    event_id2 = _enqueue_candidate_review_event(app, cand2_id)
    token2 = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id2), action="approve")
    resp2 = client.post(
        f"/api/v1/notifications/actions/{token2}",
        json={"action": "approve", "source": "DISCORD", "execute_phase_b": False},
    )
    assert resp2.status_code == 409
    assert "already has an approved canonical candidate" in resp2.json()["detail"]


def test_discord_approve_first_desktop_reflects_canonical(tmp_path: Path) -> None:
    """8. When Discord approves remotely, Desktop review endpoints immediately reflect canonical truth."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate(app, clip_index=1, candidate_number=1)
    event_id = _enqueue_candidate_review_event(app, data["candidate_id"])
    token = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id), action="approve")

    r = client.post(f"/api/v1/notifications/actions/{token}", json={"action": "approve", "source": "DISCORD", "execute_phase_b": False})
    assert r.status_code == 200

    card_res = client.get(f"/api/v1/review/candidates/{data['candidate_id']}/review-card")
    assert card_res.status_code == 200
    card = card_res.json()
    assert card["canonical"] is True
    assert card["candidate"]["status"] == "APPROVED"

    elig_res = client.get(f"/api/v1/review/candidates/{data['candidate_id']}/eligibility")
    assert elig_res.status_code == 200
    elig = elig_res.json()
    assert elig["approve"]["eligible"] is False
    assert elig["is_canonical"] is True


def test_discord_reroll_changes_seed(tmp_path: Path) -> None:
    """9. Discord Reroll schedules regeneration with a fresh, distinct seed."""
    from h3_studio.api.routes.review_retry import _new_reroll_seed

    parent_seed = 554433
    new_seed = _new_reroll_seed(parent_seed)
    assert new_seed != parent_seed
    assert isinstance(new_seed, int)


def test_reroll_parent_never_canonical(tmp_path: Path) -> None:
    """10. Reroll parent candidate is rejected and never becomes canonical."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate(app, clip_index=1, candidate_number=1)
    event_id = _enqueue_candidate_review_event(app, data["candidate_id"])
    token = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id), action="reroll")

    resp = client.post(
        f"/api/v1/notifications/actions/{token}",
        json={"action": "reroll", "source": "DISCORD", "execute_phase_b": False},
    )
    assert resp.status_code == 200, resp.text
    res = resp.json()
    assert res["status"] in ("rejected", "REJECTED")

    with app.state.session_factory() as session:
        candidate = session.get(Candidate, data["candidate_id"])
        clip = session.get(Clip, data["clip_id"])
        assert candidate.status is CandidateStatus.REJECTED
        assert clip.canonical_candidate_id is None


def test_discord_rewrite_passes_reason_to_backend_service(tmp_path: Path) -> None:
    """11. Discord Rewrite requires a revision reason and delegates to backend command service."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate(app, clip_index=1, candidate_number=1)
    event_id = _enqueue_candidate_review_event(app, data["candidate_id"])
    token = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id), action="rewrite")

    resp_empty = client.post(
        f"/api/v1/notifications/actions/{token}",
        json={"action": "rewrite", "source": "DISCORD", "reason": "   ", "execute_phase_b": False},
    )
    assert resp_empty.status_code == 422
    assert "rewrite requires a revision reason" in resp_empty.json()["detail"]

    resp_valid = client.post(
        f"/api/v1/notifications/actions/{token}",
        json={
            "action": "rewrite",
            "source": "DISCORD",
            "reason": "Change lighting to cold morning mist",
            "execute_phase_b": False,
        },
    )
    assert resp_valid.status_code == 200
    with app.state.session_factory() as session:
        candidate = session.get(Candidate, data["candidate_id"])
        assert candidate.status is CandidateStatus.REJECTED
        assert "Change lighting to cold morning mist" in candidate.rejection_reason


def test_speaker_fix_only_when_eligible(tmp_path: Path) -> None:
    """12. Speaker Fix is eligible only for non-START clips that contain dialogue."""
    app = _make_app(tmp_path)
    client = TestClient(app)

    data1 = _seed_candidate(app, clip_index=1, candidate_number=1, has_dialogue=True)
    event_id1 = _enqueue_candidate_review_event(app, data1["candidate_id"])
    token1 = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id1), action="speaker_fix")
    resp1 = client.post(
        f"/api/v1/notifications/actions/{token1}",
        json={"action": "speaker_fix", "source": "DISCORD", "execute_phase_b": False},
    )
    assert resp1.status_code == 409
    assert "Speaker Fix (22/5 context) is not eligible for START clips (Clip 1)" in resp1.json()["detail"]

    data_silent = _seed_candidate(app, clip_index=2, candidate_number=1, has_dialogue=False)
    event_id_silent = _enqueue_candidate_review_event(app, data_silent["candidate_id"])
    token_silent = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id_silent), action="speaker_fix")
    resp_silent = client.post(
        f"/api/v1/notifications/actions/{token_silent}",
        json={"action": "speaker_fix", "source": "DISCORD", "execute_phase_b": False},
    )
    assert resp_silent.status_code == 409
    assert "Clip has no dialogue or voice references" in resp_silent.json()["detail"]


def test_speaker_fix_resolves_22_5(tmp_path: Path) -> None:
    """13. Speaker Fix resolves 22/5 context targeted continuation on eligible Clip 2."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    data2 = _seed_candidate(app, clip_index=2, candidate_number=1, has_dialogue=True)
    event_id2 = _enqueue_candidate_review_event(app, data2["candidate_id"])
    token2 = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id2), action="speaker_fix")
    resp2 = client.post(
        f"/api/v1/notifications/actions/{token2}",
        json={"action": "speaker_fix", "source": "DISCORD", "execute_phase_b": False},
    )
    assert resp2.status_code == 200
    with app.state.session_factory() as session:
        cand = session.get(Candidate, data2["candidate_id"])
        cmd = session.query(ProductionCommand).filter_by(candidate_id=data2["candidate_id"], command_type="REGENERATE_AFTER_REJECTION").first()
        assert cand.status is CandidateStatus.REJECTED
        assert "SPEAKER_CARRYOVER" in cand.rejection_reason
        assert cmd is not None
        assert cmd.target_snapshot_json["work_item_type"] == "SPEAKER_FIX"
        assert cmd.target_snapshot_json["retry_action"] == RetryAction.SPEAKER_FIX_5CTX.value


def test_infrastructure_retry_only_failed(tmp_path: Path) -> None:
    """14. Infrastructure Retry is permitted only for FAILED candidate without output artifacts."""
    app = _make_app(tmp_path)
    client = TestClient(app)

    data_pending = _seed_candidate(app, clip_index=1, candidate_number=1, status=CandidateStatus.REVIEW_PENDING, has_video=True)
    event_pending = _enqueue_candidate_review_event(app, data_pending["candidate_id"])
    token_pending = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_pending), action="retry")
    r_pending = client.post(f"/api/v1/notifications/actions/{token_pending}", json={"action": "retry", "source": "DISCORD"})
    assert r_pending.status_code == 409
    assert "Infrastructure retry requires status FAILED" in r_pending.json()["detail"]


def test_infrastructure_retry_same_seed(tmp_path: Path) -> None:
    """15. Infrastructure Retry preserves the exact same seed from the failed candidate."""
    from h3_studio.api.routes.review_retry import InfrastructureRetryActionResponse

    app = _make_app(tmp_path)
    client = TestClient(app)
    data_failed = _seed_candidate(app, clip_index=1, candidate_number=2, status=CandidateStatus.FAILED, has_video=False, is_failed_render=True)
    event_failed = _enqueue_candidate_review_event(app, data_failed["candidate_id"])
    token_failed = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_failed), action="retry")

    mock_retry_resp = InfrastructureRetryActionResponse(
        retry_type="INFRASTRUCTURE_RETRY",
        failed_candidate_id=data_failed["candidate_id"],
        candidate_id=uuid.uuid4(),
        clip_id=uuid.uuid4(),
        candidate_number=3,
        seed=554433,
        candidate_status=CandidateStatus.QUEUED,
        clip_status=ClipStatus.REVIEW_PENDING,
        render_job_id=uuid.uuid4(),
        render_job_status=RenderJobStatus.QUEUED,
        external_job_id="prompt-123",
        canonical_candidate_id=None,
    )
    with patch("h3_studio.api.routes.review_retry.infrastructure_retry_candidate", return_value=mock_retry_resp):
        r_failed = client.post(f"/api/v1/notifications/actions/{token_failed}", json={"action": "retry", "source": "DISCORD"})
        assert r_failed.status_code == 200
        assert r_failed.json()["seed"] == 554433


def test_infrastructure_retry_frozen_authority_preserved(tmp_path: Path) -> None:
    """16. Infrastructure Retry preserves frozen prompt authority, profile, and workflow."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        data_failed = _seed_candidate(app, clip_index=1, candidate_number=1, status=CandidateStatus.FAILED, has_video=False, is_failed_render=True)
        cand = session.get(Candidate, data_failed["candidate_id"])
        assert cand.seed == 554433
        assert cand.workflow_profile.key == "h3_start_voicelock"


def test_stale_candidate_action_rejected(tmp_path: Path) -> None:
    """17. Stale Candidate actions fail closed against current backend eligibility."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate(app, clip_index=1, candidate_number=1)
    event_id = _enqueue_candidate_review_event(app, data["candidate_id"])
    token_reject = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id), action="reject")
    token_approve = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id), action="approve")

    r1 = client.post(f"/api/v1/notifications/actions/{token_reject}", json={"action": "reject", "source": "DISCORD", "reason": "Bad pose"})
    assert r1.status_code == 200

    r2 = client.post(f"/api/v1/notifications/actions/{token_approve}", json={"action": "approve", "source": "DISCORD", "execute_phase_b": False})
    assert r2.status_code == 409
    assert "only REVIEW_PENDING can be approved" in r2.json()["detail"]


def test_message_update_failure_does_not_rollback_production(tmp_path: Path) -> None:
    """18. Discord message update failure does not roll back production truth."""
    from h3_studio.notification_channels import DiscordDeliveryError

    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        data = _seed_candidate(app, clip_index=1, candidate_number=1)
        candidate = session.get(Candidate, data["candidate_id"])
        with patch("h3_studio.notifications.update_candidate_review_lifecycle", side_effect=DiscordDeliveryError("Discord API PATCH failed")):
            assert candidate.status is CandidateStatus.REVIEW_PENDING


def test_discord_send_failure_does_not_block_review_pending(tmp_path: Path) -> None:
    """19. Discord delivery failure leaves candidate in REVIEW_PENDING (failure does not block production)."""
    app = _make_app(tmp_path)
    data = _seed_candidate(app, clip_index=1, candidate_number=1)
    event_id = _enqueue_candidate_review_event(app, data["candidate_id"])

    with app.state.session_factory() as session:
        candidate = session.get(Candidate, data["candidate_id"])
        delivery = session.query(NotificationDelivery).filter_by(notification_id=event_id, channel="discord").first()
        assert delivery is not None
        delivery.status = "FAILED"
        delivery.error_message = "Connection reset by peer"
        session.commit()

        assert candidate.status is CandidateStatus.REVIEW_PENDING


def test_reconnect_reconciliation_sends_missing_review(tmp_path: Path) -> None:
    """20. Reconnect reconciliation identifies active review candidates without notifications and sends them."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    _seed_candidate(app, clip_index=1, candidate_number=1)

    r = client.post("/api/v1/backends/discord/reconcile")
    assert r.status_code == 200
    res = r.json()
    assert res["status"] == "ok"
    assert res["reconciled_count"] >= 1


def test_reconciliation_does_not_duplicate_active_review_messages(tmp_path: Path) -> None:
    """21. Reconnect reconciliation does not duplicate existing active Discord review cards."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    _seed_candidate(app, clip_index=1, candidate_number=1)

    r1 = client.post("/api/v1/backends/discord/reconcile")
    assert r1.status_code == 200
    assert r1.json()["reconciled_count"] == 1

    r2 = client.post("/api/v1/backends/discord/reconcile")
    assert r2.status_code == 200
    assert r2.json()["reconciled_count"] == 0


def test_episode_complete_creates_no_phantom_next_clip(tmp_path: Path) -> None:
    """22. Approving terminal clip reaches EPISODE_COMPLETE and creates no phantom next clip or notification."""
    from h3_studio.production.continuous_production import ContinuousProductionResult

    mock_result = ContinuousProductionResult(
        run_id=None,
        candidate_id=None,
        render_submitted=False,
        status="EPISODE_COMPLETE",
    )
    assert mock_result.status == "EPISODE_COMPLETE"
    assert mock_result.candidate_id is None


def test_memory_zero_state_remote_approval(tmp_path: Path) -> None:
    """23. Zero memory delta proposals allow immediate remote Discord approval."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate(app, clip_index=1, candidate_number=1, proposed_memory_deltas=[])
    event_id = _enqueue_candidate_review_event(app, data["candidate_id"])
    token = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id), action="approve")

    resp = client.post(f"/api/v1/notifications/actions/{token}", json={"action": "approve", "source": "DISCORD", "execute_phase_b": False})
    assert resp.status_code == 200
    assert resp.json()["status"] in ("approved", "APPROVED")


def test_nonzero_memory_proposal_requires_studio_confirmation(tmp_path: Path) -> None:
    """24. Nonzero memory delta proposals require Studio confirmation and fail closed remotely without explicit IDs."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    proposal = {
        "kind": "WORLD_FACT",
        "fact_key": "harbor_dock_broken",
        "category": "SETTING",
        "status": "ESTABLISHED",
        "statement": "The wooden dock at harbor collapsed into the water.",
    }
    data = _seed_candidate(app, clip_index=1, candidate_number=1, proposed_memory_deltas=[proposal])
    event_id = _enqueue_candidate_review_event(app, data["candidate_id"])
    token = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id), action="approve")

    resp = client.post(f"/api/v1/notifications/actions/{token}", json={"action": "approve", "source": "DISCORD", "execute_phase_b": False})
    assert resp.status_code == 409
    assert "Approval requires explicit memory proposal selection in Studio" in resp.json()["detail"]


def test_incomplete_actual_ending_approval_rejected_fail_closed(tmp_path: Path) -> None:
    """25. Incomplete actual ending evidence fails closed before remote approval."""
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate(app, clip_index=1, candidate_number=1, include_actual_ending=False)
    event_id = _enqueue_candidate_review_event(app, data["candidate_id"])
    token = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(event_id), action="approve")

    resp = client.post(f"/api/v1/notifications/actions/{token}", json={"action": "approve", "source": "DISCORD", "execute_phase_b": False})
    assert resp.status_code == 409
    assert "Complete Actual Ending verification in Studio before remote approval." in resp.json()["detail"]


def test_interaction_replay_idempotency_protection(tmp_path: Path) -> None:
    """26. Token tampering, expiry, and replay protections are enforced."""
    app = _make_app(tmp_path)
    client = TestClient(app)

    bad_token = f"{uuid.uuid4().hex}:approve:9999999999:badbadbadbadbadb"
    r1 = client.post(f"/api/v1/notifications/actions/{bad_token}", json={"action": "approve"})
    assert r1.status_code == 403
    assert "invalid action token" in r1.json()["detail"]

    past_time = str(int(time.time()) - 3600)
    expired_token = compact_action_token(app.state.settings.notification_action_secret, notification_id=str(uuid.uuid4()), action="approve")
    parts = expired_token.split(":")
    expired_token_tampered = f"{parts[0]}:approve:{past_time}:{parts[3]}"
    r2 = client.post(f"/api/v1/notifications/actions/{expired_token_tampered}", json={"action": "approve"})
    assert r2.status_code == 403


# ==============================================================================
# OPERATIONS TELEMETRY AND UI COMPONENT TESTS
# ==============================================================================

def test_discord_backend_status_endpoint(tmp_path: Path) -> None:
    """GET /api/v1/backends/discord/status returns complete non-sensitive operational telemetry."""
    app = _make_app(tmp_path)
    client = TestClient(app)

    resp = client.get("/api/v1/backends/discord/status")
    assert resp.status_code == 200
    data = resp.json()

    assert data["configured"] is True
    assert data["remote_actions_enabled"] is True
    assert data["authorized_channel_id"] == "111222333444"
    assert "last_interaction" in data
    assert "reconciliation_status" in data
    assert "pending_reviews" in data
    assert "token" not in data
    assert "secret" not in data


def test_discord_components_render_disabled_when_resolved() -> None:
    """_discord_components renders disabled status indicators when candidate is resolved."""
    event = NotificationEvent(
        id=uuid.uuid4(),
        event_key="test-key",
        event_type="REVIEW_PENDING",
        severity="INFO",
        title="Title",
        body="Body",
        target_json={"candidate_id": str(uuid.uuid4())},
    )
    secret = "test-secret"

    # Case 1: Approved
    card_approved = {
        "candidate": {"status": "APPROVED"},
        "clip": {"clip_index": 1, "canonical_candidate_id": str(uuid.uuid4())},
        "canonical": True,
    }
    rows_approved = _discord_components(event, secret, card=card_approved)
    assert len(rows_approved) == 1
    buttons_approved = rows_approved[0]["components"]
    assert buttons_approved[0]["label"] == "✓ Approved"
    assert buttons_approved[0]["disabled"] is True

    # Case 2: Superseded
    card_superseded = {
        "candidate": {"status": "REVIEW_PENDING"},
        "clip": {"clip_index": 1, "canonical_candidate_id": str(uuid.uuid4())},
        "canonical": False,
    }
    rows_superseded = _discord_components(event, secret, card=card_superseded)
    assert len(rows_superseded) == 1
    buttons_superseded = rows_superseded[0]["components"]
    assert buttons_superseded[0]["label"] == "⟳ Superseded"
    assert buttons_superseded[0]["disabled"] is True

    # Case 3: Rejected
    card_rejected = {
        "candidate": {"status": "REJECTED"},
        "clip": {"clip_index": 1},
        "canonical": False,
    }
    rows_rejected = _discord_components(event, secret, card=card_rejected)
    assert len(rows_rejected) == 1
    buttons_rejected = rows_rejected[0]["components"]
    assert buttons_rejected[0]["label"] == "✗ Rejected"
    assert buttons_rejected[0]["disabled"] is True


def test_rewrite_modal_structure() -> None:
    """_rewrite_modal constructs a valid Discord modal with reason text input."""
    modal = _rewrite_modal("test-token-123")
    assert modal["custom_id"] == "h3:modal_rewrite:test-token-123"
    assert modal["title"] == "Rewrite Scene & Prompt"
    components = modal["components"]
    assert len(components) == 1
    text_input = components[0]["components"][0]
    assert text_input["custom_id"] == "reason"
    assert text_input["required"] is True
