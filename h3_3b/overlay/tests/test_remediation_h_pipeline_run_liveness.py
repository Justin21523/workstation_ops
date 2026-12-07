"""Comprehensive targeted regression tests for Pre-Phase-B Remediation H:
Authoritative PipelineRun Liveness & Retirement.

Covers:
- Matrix Scenarios A through O
- Exact acceptance shape:
  - Episode canonical Clip 12
  - Target Clip 13
  - Ancient RUNNING PipelineRun (RESOURCE_ACQUIRE, clip_id=NULL, candidate_id=NULL)
  - Heartbeat/lease expired, no active owner
  - Public generate-next endpoint passes admission
  - Genuinely live PipelineRun still blocks duplicate request
  - Idempotency / duplicate protection preserved
  - Crash/restart recovery cleans abandoned runs
  - Audit history preserved
- Section 20-22: Real database read-only verification
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings
from h3_studio.db.models import (
    Act,
    Candidate,
    Clip,
    Episode,
    PipelineRun,
    PipelineRunEvent,
    Project,
)
from h3_studio.domain.enums import CandidateStatus, ClipStatus, ProductionStatus
from h3_studio.main import create_app
from h3_studio.production.continuous_production import (
    ContinuousProductionResult,
    auto_produce_next,
)
from h3_studio.production.pipeline_authority import (
    PipelineRunLiveness,
    classify_pipeline_run,
    is_pipeline_run_authoritatively_active,
    recover_stale_pipeline_runs,
    resolve_pipeline_run_target_clip_index,
    retire_pipeline_run,
)
from h3_studio.production.production_context import build_production_context
from h3_studio.production.production_lease import try_claim_episode_production_lease


def _make_app(tmp_path: Path):
    db_path = tmp_path / "test_rem_h.db"
    settings = AppSettings(
        database_url=f"sqlite:///{db_path.as_posix()}",
        environment="test",
        project_root=tmp_path,
        comfyui_output_root=tmp_path / "output",
        notification_action_secret="test-secret-rem-h-32bytes-padding!!",
        discord_enabled=False,
    )
    app = create_app(settings)
    from h3_studio.db.base import Base

    Base.metadata.create_all(app.state.engine)
    return app


def _seed_project_and_episode(session: Session, num_clips: int = 12) -> tuple[Project, Episode, list[Clip]]:
    project = Project(
        name="Test Project H",
        slug="test-project-h",
    )
    session.add(project)
    session.flush()

    episode = Episode(
        project_id=project.id,
        episode_number=1,
        title="Episode 1",
        production_status=ProductionStatus.IDLE,
    )
    session.add(episode)
    session.flush()

    act = Act(
        episode_id=episode.id,
        sequence_number=1,
        title="Act 1",
    )
    session.add(act)
    session.flush()

    clips: list[Clip] = []
    prev_clip_id = None
    for i in range(1, num_clips + 1):
        clip = Clip(
            episode_id=episode.id,
            act_id=act.id,
            clip_index=i,
            status=ClipStatus.ACCEPTED,
            previous_canonical_clip_id=prev_clip_id,
            actual_ending_state_json={"mood": "neutral", "summary": f"Clip {i} ended"},
        )
        session.add(clip)
        session.flush()

        cand = Candidate(
            clip_id=clip.id,
            candidate_number=1,
            status=CandidateStatus.APPROVED,
            approved_at=datetime.now(),
            canonical_latent_path=f"/canonical/clip_{i:06d}.safetensors",
            canonical_video_path=f"/canonical/clip_{i:06d}.mp4",
            latent_path=f"/canonical/clip_{i:06d}.safetensors",
            video_path=f"/canonical/clip_{i:06d}.mp4",
            final_prompt=f"Clip {i} prompt",
        )
        session.add(cand)
        session.flush()
        clip.canonical_candidate_id = cand.id
        prev_clip_id = clip.id
        clips.append(clip)

    target_clip = Clip(
        episode_id=episode.id,
        act_id=act.id,
        clip_index=num_clips + 1,
        status=ClipStatus.PLANNED,
        previous_canonical_clip_id=prev_clip_id,
    )
    session.add(target_clip)
    session.flush()

    episode.last_canonical_clip_id = clips[-1].id
    episode.current_clip_id = target_clip.id
    session.commit()
    return project, episode, clips


def test_scenario_a_m_ancient_running_resource_acquire_does_not_block(tmp_path: Path) -> None:
    """Scenario A & M: Ancient RUNNING RESOURCE_ACQUIRE row with no owner does not block new production."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _, episode, _ = _seed_project_and_episode(session, num_clips=12)

        stale_time = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=12)
        stale_run = PipelineRun(
            id=uuid.uuid4(),
            episode_id=episode.id,
            stage="RESOURCE_ACQUIRE",
            status="RUNNING",
            automation_mode="ASSISTED",
            clip_id=None,
            candidate_id=None,
            idempotency_key="f15f2-luca-clip13-spoken-retry-003c",
            started_at=stale_time,
            created_at=stale_time,
            updated_at=stale_time,
        )
        session.add(stale_run)
        session.commit()

        # Check classification
        liveness = classify_pipeline_run(stale_run, session, target_clip_index=13)
        assert liveness in (PipelineRunLiveness.STALE_ABANDONED_RUN, PipelineRunLiveness.SUPERSEDED_RUN)

        # Authority check
        assert not is_pipeline_run_authoritatively_active(stale_run, session, target_clip_index=13)

        # Recovery retires it
        retired = recover_stale_pipeline_runs(session, episode_id=episode.id, target_clip_index=13)
        assert len(retired) == 1
        assert retired[0].id == stale_run.id
        assert stale_run.status == "FAILED"
        assert stale_run.error_code in ("ABANDONED_PIPELINE_RUN", "SUPERSEDED_PIPELINE_RUN")

        # Events preserved
        events = session.scalars(select(PipelineRunEvent).where(PipelineRunEvent.run_id == stale_run.id)).all()
        assert len(events) >= 1
        assert events[-1].event_type == "RECOVERY_RETIRED"


def test_scenario_b_target_resolution_from_idempotency_and_evidence(tmp_path: Path) -> None:
    """Scenario B: Target clip index is safely resolved even when clip_id and candidate_id are NULL."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _, episode, clips = _seed_project_and_episode(session, num_clips=12)

        # Case 1: Regex in idempotency key
        run1 = PipelineRun(
            id=uuid.uuid4(),
            episode_id=episode.id,
            stage="RESOURCE_ACQUIRE",
            status="RUNNING",
            automation_mode="ASSISTED",
            idempotency_key="auto-produce-clip13-run",
        )
        session.add(run1)
        assert resolve_pipeline_run_target_clip_index(run1, session) == 13

        # Case 2: Structured advance-after-approval key
        run2 = PipelineRun(
            id=uuid.uuid4(),
            episode_id=episode.id,
            stage="RESOURCE_ACQUIRE",
            status="RUNNING",
            automation_mode="ASSISTED",
            idempotency_key=f"advance-after-approval:{clips[-1].canonical_candidate_id}",
        )
        session.add(run2)
        assert resolve_pipeline_run_target_clip_index(run2, session) == 13

        # Case 3: Planning evidence json
        run3 = PipelineRun(
            id=uuid.uuid4(),
            episode_id=episode.id,
            stage="RESOURCE_ACQUIRE",
            status="RUNNING",
            automation_mode="ASSISTED",
            idempotency_key="custom-key-no-clip-in-name",
            planning_evidence_json={"planning": {"packet": {"clip_index": 14}}},
        )
        session.add(run3)
        assert resolve_pipeline_run_target_clip_index(run3, session) == 14


def test_scenario_c_d_canonical_advancement_supersedes_pipeline_run(tmp_path: Path) -> None:
    """Scenario C & D: Canonical advancement removes historical PipelineRun operational authority."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _, episode, _ = _seed_project_and_episode(session, num_clips=12)

        # Historical run targeting Clip 10 (which is already accepted / canonical Clip 12)
        old_run = PipelineRun(
            id=uuid.uuid4(),
            episode_id=episode.id,
            stage="RESOURCE_ACQUIRE",
            status="RUNNING",
            automation_mode="ASSISTED",
            idempotency_key="f15-clip10-run",
        )
        session.add(old_run)
        session.commit()

        liveness = classify_pipeline_run(old_run, session)
        assert liveness == PipelineRunLiveness.SUPERSEDED_RUN
        assert not is_pipeline_run_authoritatively_active(old_run, session)

        # Retirement marks reason as SUPERSEDED_BY_CANONICAL_PROMOTION
        recover_stale_pipeline_runs(session, episode_id=episode.id)
        assert old_run.status == "FAILED"
        assert old_run.error_code == "SUPERSEDED_BY_CANONICAL_PROMOTION"


def test_scenario_e_newer_pipeline_run_supersedes_older(tmp_path: Path) -> None:
    """Scenario E: Newer PipelineRun for same episode supersedes older abandoned run without active lease."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _, episode, _ = _seed_project_and_episode(session, num_clips=12)

        t1 = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=10)
        t2 = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=5)

        older_run = PipelineRun(
            id=uuid.uuid4(),
            episode_id=episode.id,
            stage="RESOURCE_ACQUIRE",
            status="RUNNING",
            automation_mode="ASSISTED",
            idempotency_key="older-run-clip13",
            created_at=t1,
            updated_at=t1,
        )
        newer_run = PipelineRun(
            id=uuid.uuid4(),
            episode_id=episode.id,
            stage="QUALITY_VALIDATION",
            status="FAILED",
            automation_mode="ASSISTED",
            idempotency_key="newer-run-clip13",
            created_at=t2,
            updated_at=t2,
        )
        session.add(older_run)
        session.add(newer_run)
        session.commit()

        liveness = classify_pipeline_run(older_run, session, target_clip_index=13)
        assert liveness == PipelineRunLiveness.SUPERSEDED_RUN
        assert not is_pipeline_run_authoritatively_active(older_run, session, target_clip_index=13)


def test_scenario_f_g_production_context_and_readiness_agree(tmp_path: Path) -> None:
    """Scenario F & G: production-context and readiness agree that an obsolete PipelineRun is not active work."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _, episode, _ = _seed_project_and_episode(session, num_clips=12)

        stale_time = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=5)
        stale_run = PipelineRun(
            id=uuid.uuid4(),
            episode_id=episode.id,
            stage="RESOURCE_ACQUIRE",
            status="RUNNING",
            automation_mode="ASSISTED",
            idempotency_key="stale-clip13-key",
            created_at=stale_time,
            updated_at=stale_time,
        )
        session.add(stale_run)
        session.commit()

        ctx = build_production_context(session, episode.id)
        assert ctx["has_active_work"] is False
        assert ctx["active_work_detail"]["kind"] is None
        assert ctx["primary_action"] != "RESUME_PRODUCTION"
        assert ctx["primary_action"] in ("GENERATE_NEXT_CLIP", "BLOCKED")


def test_scenario_h_n_fresh_running_pipeline_run_blocks_duplicate(tmp_path: Path) -> None:
    """Scenario H & N: Fresh RUNNING PipelineRun with valid owner DOES block duplicate generation."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _, episode, _ = _seed_project_and_episode(session, num_clips=12)

        live_run = PipelineRun(
            id=uuid.uuid4(),
            episode_id=episode.id,
            stage="RESOURCE_ACQUIRE",
            status="RUNNING",
            automation_mode="ASSISTED",
            idempotency_key="live-clip13-run",
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
        session.add(live_run)
        session.flush()

        # Claim lease
        try_claim_episode_production_lease(
            session,
            episode_id=episode.id,
            command_id=live_run.id,
            kind="PIPELINE_RUN",
        )
        session.commit()

        # Must be authoritatively active
        assert is_pipeline_run_authoritatively_active(live_run, session, target_clip_index=13)

        # Context reports active work
        ctx = build_production_context(session, episode.id)
        assert ctx["has_active_work"] is True
        assert ctx["active_work_detail"]["kind"] == "PIPELINE"

        # Another run attempt with DIFFERENT idempotency key MUST be rejected
        with pytest.raises(RuntimeError, match="another production run is already active"):
            from unittest.mock import MagicMock
            req = MagicMock()
            req.app.state.session_factory = app.state.session_factory
            import asyncio
            asyncio.run(auto_produce_next(req, episode.id, idempotency_key="different-key-123456"))


def test_scenario_i_j_restart_recovery_clears_abandoned_authority(tmp_path: Path) -> None:
    """Scenario I & J: Restart/recovery sweep recovers abandoned runs without manual DB cleanup."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _, episode, _ = _seed_project_and_episode(session, num_clips=12)

        stale_time = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=2)
        abandoned_run = PipelineRun(
            id=uuid.uuid4(),
            episode_id=episode.id,
            stage="RESOURCE_ACQUIRE",
            status="RUNNING",
            automation_mode="ASSISTED",
            idempotency_key="crashed-server-run",
            created_at=stale_time,
            updated_at=stale_time,
        )
        session.add(abandoned_run)
        session.commit()

        # Run recovery sweep (as lifespan does on startup)
        retired = recover_stale_pipeline_runs(session)
        assert len(retired) == 1
        assert retired[0].id == abandoned_run.id
        assert abandoned_run.status == "FAILED"
        assert abandoned_run.error_code == "ABANDONED_PIPELINE_RUN"

        # Now production context shows ready for new work
        ctx = build_production_context(session, episode.id)
        assert ctx["has_active_work"] is False
        assert ctx["primary_action"] != "RESUME_PRODUCTION"
        assert ctx["primary_action"] in ("GENERATE_NEXT_CLIP", "BLOCKED")


def test_scenario_k_audit_history_preserved(tmp_path: Path) -> None:
    """Scenario K: Retiring a run never deletes rows; transitions and events are appended."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _, episode, _ = _seed_project_and_episode(session, num_clips=12)

        run = PipelineRun(
            id=uuid.uuid4(),
            episode_id=episode.id,
            stage="RESOURCE_ACQUIRE",
            status="RUNNING",
            automation_mode="ASSISTED",
            idempotency_key="audit-history-test-run",
        )
        session.add(run)
        session.flush()

        initial_event = PipelineRunEvent(
            id=uuid.uuid4(),
            run_id=run.id,
            sequence=1,
            event_type="PREPARATION_STARTED",
            previous_status=None,
            next_status="RUNNING",
            payload_json={"stage": "RESOURCE_ACQUIRE"},
            actor_type="SYSTEM",
        )
        session.add(initial_event)
        session.commit()

        retire_pipeline_run(session, run, reason="ABANDONED_PIPELINE_RUN")
        session.commit()

        # Check that both events exist in order
        events = session.scalars(
            select(PipelineRunEvent).where(PipelineRunEvent.run_id == run.id).order_by(PipelineRunEvent.sequence)
        ).all()
        assert len(events) == 2
        assert events[0].event_type == "PREPARATION_STARTED"
        assert events[1].event_type == "RECOVERY_RETIRED"
        assert events[1].payload_json["reason"] == "ABANDONED_PIPELINE_RUN"
        assert events[1].next_status == "FAILED"


def test_scenario_l_idempotent_duplicate_generates_at_most_one_run(tmp_path: Path) -> None:
    """Scenario L: Near-simultaneous duplicate request with SAME idempotency key does not duplicate work."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _, episode, _ = _seed_project_and_episode(session, num_clips=12)

        idem_key = "idempotent-test-key-001"
        # Seed an in-flight run
        run = PipelineRun(
            id=uuid.uuid4(),
            episode_id=episode.id,
            stage="RESOURCE_ACQUIRE",
            status="RUNNING",
            automation_mode="ASSISTED",
            idempotency_key=idem_key,
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
        session.add(run)
        session.commit()

        from unittest.mock import MagicMock
        req = MagicMock()
        req.app.state.session_factory = app.state.session_factory
        import asyncio
        result = asyncio.run(auto_produce_next(req, episode.id, idempotency_key=idem_key, trigger="MANUAL"))
        assert result.status == "STARTED"
        assert result.run_id == run.id

        # Verify only one PipelineRun exists for this idempotency key
        count = session.scalar(
            select(func.count(PipelineRun.id)).where(PipelineRun.idempotency_key == idem_key)
        )
        assert count == 1


def test_scenario_o_public_generate_next_endpoint_passes_stale_admission(tmp_path: Path) -> None:
    """Scenario O: Public generate-next endpoint passes stale-run admission without 409 Conflict."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _, episode, _ = _seed_project_and_episode(session, num_clips=12)

        # Create ancient stale run exactly like acceptance defect
        stale_time = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=12)
        stale_run = PipelineRun(
            id=uuid.UUID("5ba73358-b79c-451d-a0bb-57a6e5fa52d2"),
            episode_id=episode.id,
            stage="RESOURCE_ACQUIRE",
            status="RUNNING",
            automation_mode="ASSISTED",
            clip_id=None,
            candidate_id=None,
            idempotency_key="f15f2-luca-clip13-spoken-retry-003c",
            started_at=stale_time,
            created_at=stale_time,
            updated_at=stale_time,
        )
        session.add(stale_run)
        session.commit()

    with TestClient(app) as client, patch(
        "h3_studio.production.continuous_production.auto_produce_next"
    ) as mock_produce:
        mock_produce.return_value = ContinuousProductionResult(
            run_id=uuid.uuid4(),
            candidate_id=None,
            render_submitted=False,
            status="STARTED",
        )
        response = client.post(
            f"/api/v1/planning/episodes/{episode.id}/generate-next",
            json={
                "seed": 42,
                "idempotency_key": "fresh-operator-key-clip13",
                "creative_direction": "Proceed with scene",
            },
        )
        assert response.status_code == 202, f"Expected 202 Accepted, got {response.status_code}: {response.text}"
        data = response.json()
        assert data["status"] == "STARTED"


@pytest.mark.skipif(
    os.getenv("H3_REAL_DB_ACCEPTANCE") != "1",
    reason=(
        "Opt-in live-database point-in-time acceptance check, not a deterministic "
        "regression test -- it hardcodes the specific production_command.id that "
        "existed in the real project.db at remediation-H acceptance time. Any "
        "later real production activity against that episode (a genuine, valid "
        "application behavior) legitimately creates a newer production_command, "
        "which this snapshot cannot anticipate. See "
        "acceptance_runs/phase_b2_r1c_regression_baseline_*/root_cause.md."
    ),
)
def test_real_database_stale_pipeline_run_read_only() -> None:
    """Section 20-22: Verify against the real database that 5ba73358-b79c-451d-a0bb-57a6e5fa52d2 no longer blocks."""
    from h3_studio.db.session import create_database_engine, create_session_factory

    settings = AppSettings()
    real_db_path = Path(settings.resolved_database_url.removeprefix("sqlite:///"))
    if not real_db_path.exists():
        pytest.skip(f"Real database {real_db_path} does not exist.")

    engine = create_database_engine(settings)
    factory = create_session_factory(engine)

    with factory() as session:
        stale_id = uuid.UUID("5ba73358-b79c-451d-a0bb-57a6e5fa52d2")
        run = session.get(PipelineRun, stale_id)
        if run is None:
            pytest.skip(f"PipelineRun {stale_id} not in real DB.")

        # Liveness check
        assert not is_pipeline_run_authoritatively_active(run, session, target_clip_index=13)

        # Context check
        ctx = build_production_context(session, run.episode_id)
        assert ctx["has_active_work"] is False
        assert ctx["primary_action"] in {"GENERATE_NEXT_CLIP", "RESUME_PRODUCTION"}
        if ctx["production_command"]["id"] is not None:
            assert ctx["production_command"]["id"] == "26ff966a-acbd-4338-b23e-3596e3564eba"
        assert ctx["next_clip_number"] == 13
