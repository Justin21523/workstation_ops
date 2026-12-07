"""Batch L2.6C -- TEMPORAL_CONTINUITY QCEvidenceBundle bridge regression
suite (Section 24: continuity evidence must be bound to the explicit
approved canonical predecessor, never "latest Candidate/RenderJob/
artifact"; Section 32: hash-aware cache identity)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus, ProductionStatus
from h3_studio.main import create_app
from h3_studio.production.qc_evidence import (
    build_qc_evidence_bundle,
    evaluate_temporal_continuity_evidence,
)


def _make_app(tmp_path: Path):
    db_path = tmp_path / "test_batch_l2_6c.db"
    settings = AppSettings(
        database_url=f"sqlite:///{db_path.as_posix()}",
        environment="test",
        project_root=tmp_path,
        comfyui_output_root=tmp_path / "output",
        notification_action_secret="test-secret-batch-l2-6c-32bytes-pad!",
        discord_enabled=False,
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.engine)
    return app


def _make_project_episode(session: Session):
    proj = Project(name="Proj", slug="proj")
    session.add(proj)
    session.flush()
    ep = Episode(project_id=proj.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
    session.add(ep)
    session.flush()
    return proj, ep


def _make_clip_with_candidate(
    session: Session, ep, *, clip_index: int, status=CandidateStatus.APPROVED, previous_canonical_clip_id=None,
    video_path: str | None = "video.mp4",
):
    clip = Clip(
        episode_id=ep.id, clip_index=clip_index, status=ClipStatus.ACCEPTED,
        previous_canonical_clip_id=previous_canonical_clip_id,
    )
    session.add(clip)
    session.flush()
    candidate = Candidate(clip_id=clip.id, candidate_number=1, status=status, video_path=video_path)
    session.add(candidate)
    session.flush()
    if status == CandidateStatus.APPROVED:
        clip.canonical_candidate_id = candidate.id
    session.flush()
    return clip, candidate


def test_start_clip_reports_not_applicable_not_fabricated(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
        session.commit()

        item = evaluate_temporal_continuity_evidence(session, candidate, clip)
        assert item.status == "NOT_RUN"
        assert item.details["temporal_continuity_finding"] == "NOT_APPLICABLE_START"
        assert item.details["previous_canonical_candidate_id"] is None


def test_valid_continue_chain_binds_the_correct_predecessor(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        clip1, cand1 = _make_clip_with_candidate(session, ep, clip_index=1, video_path="clip1.mp4")
        clip2, cand2 = _make_clip_with_candidate(
            session, ep, clip_index=2, previous_canonical_clip_id=clip1.id, video_path="clip2.mp4",
        )
        session.commit()

        item = evaluate_temporal_continuity_evidence(session, cand2, clip2)
        assert item.details["temporal_continuity_finding"] == "PREDECESSOR_BOUND_DIMENSIONAL_EVIDENCE_NOT_RUN"
        assert item.details["previous_canonical_candidate_id"] == str(cand1.id)
        assert item.details["rejected_candidate_used_as_continuity_source"] is False
        assert item.details["failed_candidate_used_as_continuity_source"] is False


def test_rejected_predecessor_never_bound_as_continuity_source(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        clip1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.ACCEPTED)
        session.add(clip1)
        session.flush()
        rejected = Candidate(clip_id=clip1.id, candidate_number=1, status=CandidateStatus.REJECTED, video_path="rejected.mp4")
        session.add(rejected)
        session.flush()
        # Simulate a stale canonical pointer to a since-rejected candidate.
        clip1.canonical_candidate_id = rejected.id

        clip2, cand2 = _make_clip_with_candidate(session, ep, clip_index=2, previous_canonical_clip_id=clip1.id)
        session.commit()

        item = evaluate_temporal_continuity_evidence(session, cand2, clip2)
        assert item.status == "BLOCKING"
        assert item.details["temporal_continuity_finding"] == "REJECTED_PREDECESSOR_DETECTED"
        # The critical safety property: no predecessor id is ever bound
        # when it resolves to a rejected Candidate.
        assert item.details["previous_canonical_candidate_id"] is None
        assert item.details["previous_canonical_fingerprint"] is None


def test_failed_predecessor_never_bound_as_continuity_source(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        clip1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.ACCEPTED)
        session.add(clip1)
        session.flush()
        failed = Candidate(clip_id=clip1.id, candidate_number=1, status=CandidateStatus.FAILED, video_path="failed.mp4")
        session.add(failed)
        session.flush()
        clip1.canonical_candidate_id = failed.id

        clip2, cand2 = _make_clip_with_candidate(session, ep, clip_index=2, previous_canonical_clip_id=clip1.id)
        session.commit()

        item = evaluate_temporal_continuity_evidence(session, cand2, clip2)
        assert item.status == "BLOCKING"
        assert item.details["temporal_continuity_finding"] == "FAILED_PREDECESSOR_DETECTED"
        assert item.details["previous_canonical_candidate_id"] is None


def test_wrong_clip_predecessor_link_missing_is_not_silently_accepted(tmp_path: Path) -> None:
    """A Clip whose previous_canonical_clip_id points at a Clip with no
    canonical candidate yet must never be silently treated as bound."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        clip1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.ACCEPTED)  # no canonical yet
        session.add(clip1)
        session.flush()
        clip2, cand2 = _make_clip_with_candidate(session, ep, clip_index=2, previous_canonical_clip_id=clip1.id)
        session.commit()

        item = evaluate_temporal_continuity_evidence(session, cand2, clip2)
        assert item.details["temporal_continuity_finding"] == "PREDECESSOR_HAS_NO_CANONICAL_CANDIDATE_YET"
        assert item.details["previous_canonical_candidate_id"] is None


def test_hash_aware_fingerprint_changes_when_predecessor_video_changes(tmp_path: Path) -> None:
    """Section 32: cache identity must invalidate when the PREVIOUS
    canonical artifact changes, not just the current Candidate."""
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        clip1, cand1 = _make_clip_with_candidate(session, ep, clip_index=1, video_path="clip1_v1.mp4")
        clip2, cand2 = _make_clip_with_candidate(session, ep, clip_index=2, previous_canonical_clip_id=clip1.id)
        session.commit()

        item_before = evaluate_temporal_continuity_evidence(session, cand2, clip2)
        fingerprint_before = item_before.details["previous_canonical_fingerprint"]

        cand1.video_path = "clip1_v2_rerendered.mp4"
        session.commit()

        item_after = evaluate_temporal_continuity_evidence(session, cand2, clip2)
        fingerprint_after = item_after.details["previous_canonical_fingerprint"]

        assert fingerprint_before != fingerprint_after


def test_hash_aware_fingerprint_changes_when_current_candidate_changes(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        clip1, _cand1 = _make_clip_with_candidate(session, ep, clip_index=1)
        clip2, cand2 = _make_clip_with_candidate(session, ep, clip_index=2, previous_canonical_clip_id=clip1.id, video_path="v1.mp4")
        session.commit()

        item_before = evaluate_temporal_continuity_evidence(session, cand2, clip2)
        fp_before = item_before.details["current_candidate_fingerprint"]

        cand2.video_path = "v2_reprepared.mp4"
        session.commit()

        item_after = evaluate_temporal_continuity_evidence(session, cand2, clip2)
        fp_after = item_after.details["current_candidate_fingerprint"]

        assert fp_before != fp_after


def test_bundle_includes_temporal_continuity_category(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
        session.commit()

        bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)
        categories = {item.category for item in bundle.items}
        assert "TEMPORAL_CONTINUITY" in categories
        assert "temporal_continuity" in bundle.authoritative_sources


def test_temporal_continuity_never_mutates_candidate_or_clip(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        clip1, _cand1 = _make_clip_with_candidate(session, ep, clip_index=1)
        clip2, cand2 = _make_clip_with_candidate(session, ep, clip_index=2, previous_canonical_clip_id=clip1.id)
        session.commit()
        before_status, before_canonical = cand2.status, clip2.canonical_candidate_id

        evaluate_temporal_continuity_evidence(session, cand2, clip2)
        build_qc_evidence_bundle(session, cand2.id, persist=False)

        assert cand2.status == before_status
        assert clip2.canonical_candidate_id == before_canonical
