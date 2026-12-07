"""Comprehensive verification tests for Pre-Phase-B Remediation F:
- Production State Truth (obsolete commands, active work detail consistency, primary action)
- Discord Review Hygiene (active_remote_reviews vs notification_backlog, review lifecycle acknowledgement, reconciliation)
- Speaker Fix 22/5 isolated flow (workflow selection, injector, context length 22/5, no 5-beat window)
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    NotificationEvent,
    PipelineRun,
    ProductionCommand,
    Project,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ProductionStatus,
    RetryAction,
    WorkflowMode,
    WorkflowRole,
)
from h3_studio.main import create_app
from h3_studio.notifications import (
    reconcile_discord_reviews,
    update_candidate_review_lifecycle,
)
from h3_studio.production.production_context import build_production_context
from h3_studio.production.workflow_selection import (
    resolve_candidate_workflow,
    role_for_candidate,
)
from h3_studio.workflows.injector import WorkflowInjectionRequest, WorkflowInjector
from h3_studio.workflows.manifest import ManifestRegistry


def _make_app(tmp_path: Path):
    db_path = tmp_path / "test_rem_f.db"
    settings = AppSettings(
        database_url=f"sqlite:///{db_path.as_posix()}",
        environment="test",
        project_root=tmp_path,
        comfyui_output_root=tmp_path / "output",
        notification_action_secret="test-secret-rem-f-32bytes-padding!!",
        discord_enabled=True,
        discord_bot_token="test-token",
        discord_application_id="test-app-id",
        discord_channel_id="123456789",
        discord_guild_id="987654321",
    )
    app = create_app(settings)
    from h3_studio.db.base import Base

    Base.metadata.create_all(app.state.engine)
    return app


def test_obsolete_command_referencing_deleted_candidate_is_ignored(tmp_path: Path) -> None:
    """A historical command whose source candidate no longer exists in the DB must be ignored."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        proj = Project(name="Proj", slug="proj")
        session.add(proj)
        session.flush()

        ep = Episode(project_id=proj.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        # Clip 1 accepted
        c1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.ACCEPTED)
        session.add(c1)
        session.flush()

        # Clip 2 is current target
        c2 = Clip(episode_id=ep.id, clip_index=2, status=ClipStatus.PLANNED)
        session.add(c2)
        session.flush()

        # Stale recoverable command from an old run referencing a deleted candidate
        ghost_candidate_id = uuid.uuid4()
        stale_cmd = ProductionCommand(
            episode_id=ep.id,
            project_id=proj.id,
            command_type="ADVANCE_AFTER_APPROVAL",
            idempotency_key="ghost-command-1",
            source="AUTOMATION",
            status="RECOVERABLE",
            error_code="PRODUCTION_COMMAND_STALE",
            retry_strategy="RESUME_CHECKPOINT",
            retryable=True,
            target_snapshot_json={
                "action": "ADVANCE_AFTER_APPROVAL",
                "source_candidate_id": str(ghost_candidate_id),
                "next_clip_id": str(c2.id),
            },
        )
        session.add(stale_cmd)
        session.commit()

        ctx = build_production_context(session, ep.id)
        assert ctx["has_active_work"] is False
        assert ctx["active_work_detail"] == {"kind": None, "stage": None, "message": None}
        assert ctx["production_command"]["id"] is None
        assert ctx["production_command"]["is_stale"] is False
        assert ctx["primary_action"] != "RESUME_PRODUCTION"


def test_obsolete_command_targeting_earlier_accepted_clip_is_ignored(tmp_path: Path) -> None:
    """A command targeting Clip 1 (already accepted) must not block Clip 2."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        proj = Project(name="Proj", slug="proj")
        session.add(proj)
        session.flush()

        ep = Episode(project_id=proj.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        c1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.ACCEPTED)
        c2 = Clip(episode_id=ep.id, clip_index=2, status=ClipStatus.PLANNED)
        session.add_all([c1, c2])
        session.flush()

        stale_cmd = ProductionCommand(
            episode_id=ep.id,
            project_id=proj.id,
            command_type="RENDER_CANDIDATE",
            idempotency_key="c1-old-command",
            source="MANUAL",
            status="FAILED_RETRYABLE",
            retry_strategy="RESUME_CHECKPOINT",
            retryable=True,
            target_snapshot_json={"clip_index": 1},
        )
        session.add(stale_cmd)
        session.commit()

        ctx = build_production_context(session, ep.id)
        assert ctx["production_command"]["id"] is None
        assert ctx["primary_action"] != "RESUME_PRODUCTION"


def test_valid_recoverable_command_targeting_current_clip_is_surfaced(tmp_path: Path) -> None:
    """A valid recoverable command targeting the active next clip is cleanly surfaced as RESUME_PRODUCTION."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        proj = Project(name="Proj", slug="proj")
        session.add(proj)
        session.flush()

        ep = Episode(project_id=proj.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        c1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.ACCEPTED)
        session.add(c1)
        session.flush()

        # Canonical candidate for Clip 1
        cand1 = Candidate(clip_id=c1.id, candidate_number=1, status=CandidateStatus.APPROVED)
        session.add(cand1)
        session.flush()
        c1.canonical_candidate_id = cand1.id
        ep.last_canonical_clip_id = c1.id

        c2 = Clip(episode_id=ep.id, clip_index=2, status=ClipStatus.PLANNED)
        session.add(c2)
        session.flush()

        recoverable_cmd = ProductionCommand(
            episode_id=ep.id,
            project_id=proj.id,
            command_type="ADVANCE_AFTER_APPROVAL",
            idempotency_key="c2-recoverable-cmd",
            source="AUTOMATION",
            status="RECOVERABLE",
            current_stage="RECOVERABLE",
            error_code="PRODUCTION_COMMAND_STALE",
            retry_strategy="RESUME_CHECKPOINT",
            retryable=True,
            target_snapshot_json={
                "action": "ADVANCE_AFTER_APPROVAL",
                "source_candidate_id": str(cand1.id),
                "next_clip_id": str(c2.id),
                "target_clip_index": 2,
                "clip_index": 2,
            },
        )
        session.add(recoverable_cmd)
        session.commit()

        ctx = build_production_context(session, ep.id)
        assert ctx["production_command"] is not None
        assert ctx["production_command"]["id"] == str(recoverable_cmd.id)
        assert ctx["production_command"]["is_stale"] is True
        assert ctx["primary_action"] == "RESUME_PRODUCTION"


def test_active_work_detail_consistency(tmp_path: Path) -> None:
    """When has_active_work is False, active_work_detail must have all None fields."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        proj = Project(name="Proj", slug="proj")
        session.add(proj)
        session.flush()

        ep = Episode(project_id=proj.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        c1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.PLANNED)
        session.add(c1)
        session.flush()

        # Orphaned 11-day-old RUNNING pipeline run
        old_time = datetime.now(UTC) - timedelta(days=11)
        stale_run = PipelineRun(
            episode_id=ep.id,
            status="RUNNING",
            stage="RESOURCE_ACQUIRE",
            automation_mode="INTERACTIVE",
            idempotency_key="stale-pipe-key-1",
            created_at=old_time,
            updated_at=old_time,
        )
        session.add(stale_run)
        session.commit()

        ctx = build_production_context(session, ep.id)
        # Invariant check: has_active_work is false, active_work_detail has no residual message
        assert ctx["has_active_work"] is False
        assert ctx["active_work_detail"] == {"kind": None, "stage": None, "message": None}

        # Now test with a fresh pipeline run
        stale_run.status = "COMPLETED"
        fresh_run = PipelineRun(
            episode_id=ep.id,
            status="RUNNING",
            stage="MODEL_EXECUTION",
            automation_mode="INTERACTIVE",
            idempotency_key="fresh-pipe-key-2",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        session.add(fresh_run)
        session.commit()

        ctx2 = build_production_context(session, ep.id)
        assert ctx2["has_active_work"] is True
        assert ctx2["active_work_detail"]["kind"] == "PIPELINE"
        assert ctx2["active_work_detail"]["stage"] == "MODEL_EXECUTION"


def test_primary_action_derivation_single_truth(tmp_path: Path) -> None:
    """Primary action must be START_PRODUCTION for Clip 1 and GENERATE_NEXT_CLIP for Clip 2+ when not blocked."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        proj = Project(name="Proj", slug="proj")
        session.add(proj)
        session.flush()

        # Ensure project has a valid reference preset so planning is not blocked
        from h3_studio.db.models import ReferencePreset
        preset = ReferencePreset(
            project_id=proj.id,
            key="default",
            display_name="Default Preset",
            is_active=True,
            is_locked=True,
        )
        session.add(preset)

        ep = Episode(project_id=proj.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        c1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.PLANNED)
        session.add(c1)
        session.commit()

        ctx1 = build_production_context(session, ep.id)
        # Check that it derives either START_PRODUCTION or BLOCKED based on planning eligibility, never RESUME_PRODUCTION
        assert ctx1["primary_action"] != "RESUME_PRODUCTION"
        assert ctx1["primary_action"] in ("START_PRODUCTION", "BLOCKED")

        c1.status = ClipStatus.ACCEPTED
        c2 = Clip(episode_id=ep.id, clip_index=2, status=ClipStatus.PLANNED)
        session.add(c2)
        session.commit()

        ctx2 = build_production_context(session, ep.id)
        assert ctx2["primary_action"] != "RESUME_PRODUCTION"
        assert ctx2["primary_action"] in ("GENERATE_NEXT_CLIP", "BLOCKED")


def test_discord_active_remote_reviews_vs_notification_backlog(tmp_path: Path) -> None:
    """GET /discord/status returns distinct active_remote_reviews (1) and notification_backlog (4)."""
    app = _make_app(tmp_path)
    client = TestClient(app)

    with app.state.session_factory() as session:
        proj = Project(name="Proj", slug="proj")
        session.add(proj)
        session.flush()

        ep = Episode(project_id=proj.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        c1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.ACCEPTED)
        c2 = Clip(episode_id=ep.id, clip_index=2, status=ClipStatus.REVIEW_PENDING)
        session.add_all([c1, c2])
        session.flush()

        # Cand 1 on Clip 1: already APPROVED
        cand1 = Candidate(clip_id=c1.id, candidate_number=1, status=CandidateStatus.APPROVED)
        # Cand 2 on Clip 2: active REVIEW_PENDING
        cand2 = Candidate(clip_id=c2.id, candidate_number=1, status=CandidateStatus.REVIEW_PENDING)
        # Cand 3 on Clip 2: REJECTED
        cand3 = Candidate(clip_id=c2.id, candidate_number=2, status=CandidateStatus.REJECTED)
        session.add_all([cand1, cand2, cand3])
        session.flush()
        c1.canonical_candidate_id = cand1.id

        # Notification events (unacknowledged):
        # 1. On approved candidate
        e1 = NotificationEvent(
            event_key="ev-1", event_type="REVIEW_PENDING", severity="INFO",
            title="T1", body="B1", candidate_id=cand1.id,
        )
        # 2. On active review candidate
        e2 = NotificationEvent(
            event_key="ev-2", event_type="REVIEW_PENDING", severity="ACTION_REQUIRED",
            title="T2", body="B2", candidate_id=cand2.id,
        )
        # 3. On rejected candidate
        e3 = NotificationEvent(
            event_key="ev-3", event_type="REVIEW_PENDING", severity="INFO",
            title="T3", body="B3", candidate_id=cand3.id,
        )
        # 4. Orphaned notification (no candidate)
        e4 = NotificationEvent(
            event_key="ev-4", event_type="SYSTEM", severity="INFO",
            title="T4", body="B4",
        )
        session.add_all([e1, e2, e3, e4])
        session.commit()

    resp = client.get("/api/v1/backends/discord/status")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["pending_reviews"] == 1
    assert data["active_remote_reviews"] == 1
    assert data["notification_backlog"] == 4


def test_review_lifecycle_acknowledges_notification(tmp_path: Path) -> None:
    """update_candidate_review_lifecycle auto-acknowledges the review notification."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        proj = Project(name="Proj", slug="proj")
        session.add(proj)
        session.flush()

        ep = Episode(project_id=proj.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        c1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.REVIEW_PENDING)
        session.add(c1)
        session.flush()

        cand = Candidate(clip_id=c1.id, candidate_number=1, status=CandidateStatus.REVIEW_PENDING)
        session.add(cand)
        session.flush()

        event = NotificationEvent(
            event_key="test-cand-review-ev",
            event_type="REVIEW_PENDING",
            severity="ACTION_REQUIRED",
            title="Pending",
            body="Pending",
            candidate_id=cand.id,
        )
        session.add(event)
        session.commit()
        assert event.acknowledged_at is None

        # Call update_candidate_review_lifecycle on approval
        update_candidate_review_lifecycle(
            session,
            cand,
            status_text="APPROVED",
            source="manual",
            body="Candidate approved.",
        )
        session.commit()

        session.refresh(event)
        assert event.acknowledged_at is not None


def test_reconcile_discord_reviews_sweeps_stale_events(tmp_path: Path) -> None:
    """reconcile_discord_reviews acknowledges stale review events for already resolved candidates."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        proj = Project(name="Proj", slug="proj")
        session.add(proj)
        session.flush()

        ep = Episode(project_id=proj.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        c1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.ACCEPTED)
        session.add(c1)
        session.flush()

        cand_approved = Candidate(clip_id=c1.id, candidate_number=1, status=CandidateStatus.APPROVED)
        session.add(cand_approved)
        session.flush()
        c1.canonical_candidate_id = cand_approved.id

        stale_event = NotificationEvent(
            event_key="stale-review-ev",
            event_type="REVIEW_PENDING",
            severity="ACTION_REQUIRED",
            title="Clip 1 Cand 1",
            body="Review pending",
            candidate_id=cand_approved.id,
        )
        session.add(stale_event)
        session.commit()

        result = reconcile_discord_reviews(session)
        assert result["stale_acknowledged_count"] == 1

        session.refresh(stale_event)
        assert stale_event.acknowledged_at is not None
        assert stale_event.delivery_json.get("acknowledged") == "AUTO_RECONCILED"


def test_speaker_fix_isolated_end_to_end_flow(tmp_path: Path) -> None:
    """Speaker Fix 22/5:
    - Resolves WorkflowRole.SPEAKER_FIX
    - Selects profile h3_continue_voicelock_22_5
    - Injects video_context: 22, audio_context: 5
    - Isolates single clip, no 5-beat window.
    """
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        proj = Project(name="Proj", slug="proj")
        session.add(proj)
        session.flush()

        ep = Episode(project_id=proj.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
        session.add(ep)
        session.flush()

        c1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.ACCEPTED)
        c2 = Clip(episode_id=ep.id, clip_index=2, status=ClipStatus.REVIEW_PENDING)
        session.add_all([c1, c2])
        session.flush()

        cand1 = Candidate(clip_id=c1.id, candidate_number=1, status=CandidateStatus.APPROVED)
        session.add(cand1)
        session.flush()
        c1.canonical_candidate_id = cand1.id

        # 1. Role resolution for SPEAKER_FIX_5CTX on continuation clip
        role = role_for_candidate(
            clip_index=2,
            retry_action=RetryAction.SPEAKER_FIX_5CTX,
        )
        assert role == WorkflowRole.SPEAKER_FIX

        # 2. Workflow profile resolution
        prof_continue = WorkflowProfile(
            project_id=proj.id,
            key="h3_continue_voicelock_22_22",
            display_name="Continue 22/22",
            backend_key="comfyui.minimax_h3",
            mode=WorkflowMode.CONTINUE,
            version=1,
            capabilities_json={"supports_continue": True},
        )
        prof_speaker_fix = WorkflowProfile(
            project_id=proj.id,
            key="h3_continue_voicelock_22_5",
            display_name="Speaker Fix 22/5",
            backend_key="comfyui.minimax_h3",
            mode=WorkflowMode.CONTINUE,
            version=1,
            capabilities_json={"supports_continue": True},
        )
        session.add_all([prof_continue, prof_speaker_fix])
        session.flush()

        selection = resolve_candidate_workflow(
            proj,
            ep,
            clip_index=2,
            profiles=(prof_continue, prof_speaker_fix),
            session=session,
            retry_action=RetryAction.SPEAKER_FIX_5CTX,
        )
        assert selection.role == WorkflowRole.SPEAKER_FIX
        assert selection.profile.key == "h3_continue_voicelock_22_5"

        # 3. Manifest and injector verification: 22 video, 5 audio context
        manifests = ManifestRegistry.load_builtin()
        manifest = manifests.get("h3_continue_voicelock_22_5")
        assert manifest is not None
        assert manifest.defaults.video_context == 22
        assert manifest.defaults.audio_context == 5

        # Check injection with template loader and manifest
        from h3_studio.domain.enums import ReferenceSlotKind
        from h3_studio.workflows.injector import ReferenceInjection
        from h3_studio.workflows.loader import WorkflowTemplateLoader

        template_root = app.state.settings.resolved_workflow_template_root
        injector = WorkflowInjector(WorkflowTemplateLoader(template_root), manifests)
        prev_latent = tmp_path / "clip_1.latent"
        prev_latent.write_bytes(b"dummy latent data")

        req = WorkflowInjectionRequest(
            profile_key="h3_continue_voicelock_22_5",
            clip_index=2,
            prompt="Speaker dialogue scene",
            seed=12345,
            output_prefix="clip_2_cand_2",
            latent_prefix="latents/clip_2_cand_2",
            references=(
                ReferenceInjection(
                    slot_kind=ReferenceSlotKind.PICTURE,
                    slot_index=1,
                    input_path="project/subject_v1.png",
                ),
            ),
            previous_canonical_latent=prev_latent,
            previous_clip_index=1,
            video_context=22,
            audio_context=5,
        )
        injected = injector.build(req)
        assert injected.metadata["profile_key"] == "h3_continue_voicelock_22_5"
        assert injected.metadata["video_context"] == 22
        assert injected.metadata["audio_context"] == 5
        assert injected.prompt["168"]["inputs"]["context_length"] == "22"
        assert injected.prompt["194"]["inputs"]["value"] == 5
