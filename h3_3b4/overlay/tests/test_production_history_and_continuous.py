from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from h3_studio.api.routes.pipeline import _status
from h3_studio.api.routes.planning import _planner_input_evidence
from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    NotificationEvent,
    PipelineRun,
    ProductionCommand,
    Project,
)
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.notifications import enqueue_notification
from h3_studio.production.continuous_production import (
    _record_command_failure,
    _record_failure,
    _set_command_stage,
    normalize_automation_mode,
)
from h3_studio.production.history import (
    ProductionHistoryError,
    delete_non_authoritative_candidate,
    delete_production_suffix,
    production_history_impact,
    reset_episode_production_history,
)


def _candidate(session, status: CandidateStatus) -> Candidate:
    project = Project(name=f"History {uuid.uuid4()}", slug=f"history-{uuid.uuid4()}")
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=status,
        video_path="candidate.mp4",
        latent_path="candidate.latent",
    )
    session.add_all([project, episode, clip, candidate])
    session.flush()
    return candidate


def test_non_authoritative_candidate_delete_is_scoped_and_removes_owned_files(session, tmp_path: Path) -> None:
    candidate = _candidate(session, CandidateStatus.REJECTED)
    (tmp_path / "candidate.mp4").write_bytes(b"video")
    (tmp_path / "candidate.latent").write_bytes(b"latent")
    candidate_id = candidate.id

    report = delete_non_authoritative_candidate(
        session,
        candidate_id,
        owned_file_roots=(tmp_path,),
    )

    assert report.deleted is True
    assert not (tmp_path / "candidate.mp4").exists()
    assert session.get(Candidate, candidate_id) is None


def test_candidate_delete_rejects_prepared_and_canonical_candidates(session) -> None:
    candidate = _candidate(session, CandidateStatus.PREPARED)
    with pytest.raises(ProductionHistoryError, match="only rejected"):
        delete_non_authoritative_candidate(session, candidate.id)


def test_auto_next_failure_is_durable(session) -> None:
    project = Project(name="Continuous", slug=f"continuous-{uuid.uuid4()}")
    episode = Episode(project=project, episode_number=1, title="Episode")
    run = PipelineRun(
        episode=episode,
        stage="AUTO_NEXT",
        status="RUNNING",
        automation_mode="AUTO",
        idempotency_key=f"auto-{uuid.uuid4()}",
    )
    session.add_all([project, episode, run])
    session.commit()

    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    _record_failure(factory, run.id, "AUTO_NEXT_FAILED", "provider unavailable")
    session.expire_all()
    refreshed = session.get(PipelineRun, run.id)
    assert refreshed is not None
    assert refreshed.status == "FAILED"
    assert refreshed.error_code == "AUTO_NEXT_FAILED"


def test_phase_b_failure_keeps_retry_checkpoint_and_provider_evidence(session) -> None:
    project = Project(name="Command", slug=f"command-{uuid.uuid4()}")
    episode = Episode(project=project, episode_number=1, title="Episode")
    key = f"command-{uuid.uuid4()}"
    session.add_all([project, episode])
    session.flush()
    command = ProductionCommand(
        episode_id=episode.id,
        project_id=project.id,
        command_type="GENERATE_NEXT",
        idempotency_key=key,
        source="TEST",
        status="RUNNING",
    )
    session.add(command)
    session.commit()
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)

    _set_command_stage(factory, key, "BOUNDED_REPAIR", checkpoint={"initial_proposal": {"purpose": "x"}})
    _record_command_failure(
        factory,
        key,
        "LLM_PROVIDER_HTTP_400",
        "repair rejected",
        evidence={"http_status": 400, "request_max_tokens": 768},
    )

    session.expire_all()
    refreshed = session.scalar(
        select(ProductionCommand).where(ProductionCommand.idempotency_key == key)
    )
    assert refreshed is not None
    assert refreshed.status == "FAILED_RETRYABLE"
    assert refreshed.current_stage == "BOUNDED_REPAIR"
    assert refreshed.retryable is True
    assert refreshed.retry_strategy == "RETRY_INITIAL_PLAN"
    assert refreshed.checkpoint_json["initial_proposal"]["purpose"] == "x"
    assert refreshed.failure_evidence_json["http_status"] == 400


def test_suffix_deletion_restores_previous_canonical_clip(session) -> None:
    project = Project(name="Suffix", slug=f"suffix-{uuid.uuid4()}")
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip1 = Clip(episode=episode, clip_index=1, status=ClipStatus.ACCEPTED)
    clip2 = Clip(episode=episode, clip_index=2, status=ClipStatus.ACCEPTED)
    candidate1 = Candidate(clip=clip1, candidate_number=1, status=CandidateStatus.APPROVED)
    candidate2 = Candidate(clip=clip2, candidate_number=1, status=CandidateStatus.APPROVED)
    clip1.canonical_candidate = candidate1
    clip2.canonical_candidate = candidate2
    episode.last_canonical_clip = clip2
    session.add_all([project, episode, clip1, clip2, candidate1, candidate2])
    session.commit()

    impact = production_history_impact(session, episode.id, from_clip_index=2)
    assert impact.has_canonical is True
    report = delete_production_suffix(
        session,
        episode.id,
        2,
        confirmation="DELETE CLIP 2 ONWARD",
    )

    assert report.restored_canonical_clip_id == clip1.id
    assert session.get(Clip, clip2.id) is None
    refreshed = session.get(Episode, episode.id)
    assert refreshed is not None
    assert refreshed.last_canonical_clip_id == clip1.id


def test_reset_requires_phrase_and_preserves_episode_authored_record(session) -> None:
    project = Project(name="Reset", slug=f"reset-{uuid.uuid4()}")
    episode = Episode(project=project, episode_number=1, title="Authored Episode")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
    candidate = Candidate(clip=clip, candidate_number=1, status=CandidateStatus.FAILED)
    session.add_all([project, episode, clip, candidate])
    session.commit()

    with pytest.raises(ProductionHistoryError, match="confirmation"):
        reset_episode_production_history(session, episode.id, confirmation="RESET E1")
    reset_episode_production_history(
        session,
        episode.id,
        confirmation="RESET PRODUCTION HISTORY",
    )
    assert session.get(Episode, episode.id).title == "Authored Episode"
    assert session.query(Clip).filter(Clip.episode_id == episode.id).count() == 0
    assert session.query(Candidate).filter(Candidate.clip_id == clip.id).count() == 0


def test_planner_input_evidence_is_deterministic_and_sectioned() -> None:
    packet = {
        "episode_bible": {"theme": "homecoming"},
        "current_act": {"title": "Homecoming Light"},
        "current_scene": {"title": "Back in Portorosso"},
        "current_beat": {"objective": "See home again"},
        "creative_director_context": {"world": "coastal"},
        "story_memory": {"facts": ["the harbor is familiar"]},
    }
    import json

    serialized = json.dumps(packet, ensure_ascii=False, sort_keys=True)
    first = _planner_input_evidence(packet, serialized)
    second = _planner_input_evidence(packet, serialized)
    assert first == second
    assert first["estimated_tokens"] > 0
    assert first["sections"]["current_beat"]["sha256"]
    assert first["payload_sha256"]


def test_notification_event_key_makes_continuous_events_idempotent(session) -> None:
    first = enqueue_notification(
        session,
        event_key="review-pending:test-candidate",
        event_type="REVIEW_PENDING",
        title="Review pending",
        body="Candidate is ready for review.",
        target={"candidate_id": "candidate"},
    )
    second = enqueue_notification(
        session,
        event_key="review-pending:test-candidate",
        event_type="REVIEW_PENDING",
        title="Review pending",
        body="Candidate is ready for review.",
        target={"candidate_id": "candidate"},
    )
    assert first.id == second.id
    session.commit()
    assert session.query(NotificationEvent).count() == 1


def test_pipeline_status_never_exposes_approved_candidate_as_active(session) -> None:
    project = Project(name="Status", slug=f"status-{uuid.uuid4()}")
    episode = Episode(
        project=project,
        episode_number=1,
        title="Status episode",
        settings_json={"automation_mode": "ASSISTED"},
    )
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.ACCEPTED)
    candidate = Candidate(clip=clip, candidate_number=1, status=CandidateStatus.APPROVED)
    session.add_all([project, episode, clip, candidate])
    session.flush()
    episode.current_clip_id = clip.id
    session.commit()
    session.refresh(episode)

    result = _status(episode, session)

    assert result.active_candidate_id is None
    assert result.active_candidate_status is None
    assert result.next_action == "GENERATE_NEXT_CLIP"
    assert result.automation_mode == "AUTO"


@pytest.mark.parametrize(
    ("configured", "effective"),
    [("ASSISTED", "AUTO"), ("SEMI_AUTOMATIC", "AUTO"), ("MANUAL", "MANUAL"), ("PAUSED", "PAUSED")],
)
def test_automation_mode_normalization(configured: str, effective: str) -> None:
    assert normalize_automation_mode(configured) == effective
