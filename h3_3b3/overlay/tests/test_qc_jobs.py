from __future__ import annotations

from datetime import UTC, datetime

from h3_studio.db.models import Candidate, Clip, Episode, Project, QCJob
from h3_studio.production.qc_jobs import (
    _job_status_for_quality,
    complete_qc_job,
    enqueue_qc_job,
    fail_qc_job,
    requeue_qc_job,
)


def _candidate(session) -> Candidate:
    project = Project(name="QC project", slug="qc-project", settings_json={})
    session.add(project)
    session.flush()
    episode = Episode(project_id=project.id, episode_number=1, title="QC episode")
    session.add(episode)
    session.flush()
    clip = Clip(episode_id=episode.id, clip_index=1)
    session.add(clip)
    session.flush()
    candidate = Candidate(clip_id=clip.id, candidate_number=1)
    session.add(candidate)
    session.flush()
    return candidate


def test_qc_enqueue_is_idempotent_and_unavailable_is_not_pass(session) -> None:
    candidate = _candidate(session)
    first = enqueue_qc_job(session, candidate, adapters=("vlm_review",))
    session.commit()
    second = enqueue_qc_job(session, candidate, adapters=("vlm_review",))
    assert first.id == second.id

    complete_qc_job(
        session,
        first,
        [{"adapter_id": "vlm_review", "status": "UNAVAILABLE", "error": "no loader"}],
    )
    session.refresh(first)
    assert first.result_json["status"] == "UNAVAILABLE"
    assert first.result_json["auto_progression_allowed"] is False


def test_qc_retry_uses_exponential_delay(session) -> None:
    candidate = _candidate(session)
    job = QCJob(
        candidate_id=candidate.id,
        requested_adapters_json=["face_identity"],
        status="RUNNING",
        idempotency_key="retry-test",
    )
    session.add(job)
    session.commit()

    before = datetime.now(UTC).replace(tzinfo=None)
    fail_qc_job(session, job, "worker unavailable", max_retries=2)
    session.refresh(job)
    assert job.status == "QUEUED"
    assert job.retry_after is not None
    assert job.retry_after > before
    assert job.retry_count == 1


def test_qc_job_status_uses_blocking_quality_not_adapter_pass():
    assert _job_status_for_quality("BLOCKING", "PASS") == ("FAIL", False)


def test_qc_job_status_does_not_auto_progress_unavailable_quality():
    assert _job_status_for_quality("NOT_EVALUATED", "PASS") == ("UNAVAILABLE", False)


def test_qc_job_status_keeps_clean_pass_auto_progression_eligible():
    assert _job_status_for_quality("PASS", "PASS") == ("PASS", True)


def test_raft_visual_continuity_result_does_not_collide_with_component_key(session) -> None:
    """LF2-R4T-F13 section N: the RAFT flow adapter shares its adapter_id
    ("visual_continuity") with the deterministic boundary-frame proxy
    component key -- its result must land under a distinct
    "visual_continuity_flow" component, never silently overwrite the
    deterministic one in the unified quality report."""
    candidate = _candidate(session)
    job = enqueue_qc_job(session, candidate, adapters=("visual_continuity",))
    session.commit()

    complete_qc_job(
        session,
        job,
        [
            {
                "adapter_id": "visual_continuity",
                "adapter_version": "raft-small-1.0",
                "status": "PASS_WITH_WARNING",
                "metrics": {
                    "pair_mean_flow": {
                        "0%->25%": 8.0,
                        "25%->50%": 175.0,
                        "50%->75%": 10.0,
                        "75%->100%": 6.0,
                    }
                },
            }
        ],
    )
    session.refresh(candidate)
    components = candidate.qc_review_json["candidate_quality_report"]["components"]
    assert components["visual_continuity_flow"]["adapter_status"] == "PASS_WITH_WARNING"
    assert components["visual_continuity_flow"]["evaluator_type"] == "REAL_MODEL"


def test_transient_gpu_lease_collision_requeues_same_job(session) -> None:
    candidate = _candidate(session)
    job = QCJob(
        candidate_id=candidate.id,
        requested_adapters_json=["whisper_timeline"],
        status="RUNNING",
        worker_id="qc-worker-a",
        idempotency_key="lease-collision-test",
    )
    session.add(job)
    session.commit()

    requeue_qc_job(session, job, "GPU lease is owned by another runtime", max_retries=2)
    session.refresh(job)

    assert job.status == "QUEUED"
    assert job.worker_id is None
    assert job.retry_count == 1
    assert job.retry_after is not None
