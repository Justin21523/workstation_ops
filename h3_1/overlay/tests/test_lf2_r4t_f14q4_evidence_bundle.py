"""LF2-R4T-F14-Q4 -- production quality evidence bundle: honest provenance,
serialization round-trip, semantic-hash stability, and real reject/reroll/
approve lineage reconstruction from IDs only.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Act,
    Beat,
    Candidate,
    Clip,
    Episode,
    Project,
    Scene,
)
from h3_studio.db.session import create_database_engine, create_session_factory
from h3_studio.domain.enums import CandidateStatus, ClipStatus, RetryAction
from h3_studio.production.evidence_bundle import (
    NOT_AVAILABLE,
    build_production_quality_evidence_bundle,
)


@pytest.fixture()
def session_factory(tmp_path: Path):
    settings = AppSettings(
        environment="test", project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'studio.db'}",
    )
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    return create_session_factory(engine)


def _seed_episode(session_factory):
    with session_factory() as session:
        project = Project(name="Q4 Evidence", slug=f"q4-evidence-{uuid.uuid4().hex[:8]}")
        session.add(project)
        session.flush()
        episode = Episode(project_id=project.id, episode_number=1, title="Q4 Evidence", target_runtime_sec=600.0)
        session.add(episode)
        session.flush()
        act = Act(episode_id=episode.id, sequence_number=1, title="Act A")
        session.add(act)
        session.flush()
        scene = Scene(act_id=act.id, sequence_number=1, title="Scene A", goal="g", conflict="c")
        session.add(scene)
        session.flush()
        beat = Beat(
            scene_id=scene.id, sequence_number=1, title="Beat A", objective="o", exit_condition="e",
            min_clip_budget=1, target_clip_budget=2, max_clip_budget=2, required_events_json=[],
        )
        session.add(beat)
        session.flush()
        session.commit()
        return project.id, episode.id, beat.id


def test_evidence_bundle_for_a_plain_planned_candidate_is_honestly_sparse(session_factory) -> None:
    project_id, episode_id, beat_id = _seed_episode(session_factory)
    with session_factory() as session:
        clip = Clip(episode_id=episode_id, beat_id=beat_id, clip_index=1)
        session.add(clip)
        session.flush()
        candidate = Candidate(clip_id=clip.id, candidate_number=1)
        session.add(candidate)
        session.commit()
        candidate_id = candidate.id

    with session_factory() as session:
        candidate = session.get(Candidate, candidate_id)
        bundle = build_production_quality_evidence_bundle(session, candidate)

    assert bundle.schema_version == 1
    assert bundle.candidate_id == str(candidate_id)
    assert bundle.project_id == str(project_id)
    assert bundle.episode_id == str(episode_id)
    # No PipelineRun exists for this Candidate -- planning evidence must be
    # honestly NOT_AVAILABLE, never guessed.
    assert bundle.planning.architecture is None
    assert bundle.evidence_provenance["planning"] == NOT_AVAILABLE
    # Clip 1 has no continuation source -- honestly NOT_AVAILABLE.
    assert bundle.lineage.previous_canonical_candidate_id is None
    assert bundle.evidence_provenance["lineage.previous_canonical_candidate_id"] == NOT_AVAILABLE
    assert bundle.disposition.canonical_promotion_result is None


def test_evidence_semantic_hash_is_stable_and_sensitive(session_factory) -> None:
    _project_id, episode_id, beat_id = _seed_episode(session_factory)
    with session_factory() as session:
        clip = Clip(episode_id=episode_id, beat_id=beat_id, clip_index=1)
        session.add(clip)
        session.flush()
        candidate = Candidate(clip_id=clip.id, candidate_number=1)
        session.add(candidate)
        session.commit()
        candidate_id = candidate.id

    with session_factory() as session:
        candidate = session.get(Candidate, candidate_id)
        first = build_production_quality_evidence_bundle(session, candidate)
        second = build_production_quality_evidence_bundle(session, candidate)

    # Identical semantic content, rebuilt independently -- same hash.
    assert first.evidence_semantic_sha256 == second.evidence_semantic_sha256
    assert first.semantic_dump() == second.semantic_dump()

    with session_factory() as session:
        candidate = session.get(Candidate, candidate_id)
        candidate.rejection_reason = "UNEXPECTED_SPEECH_DETECTED"
        session.commit()
        changed = build_production_quality_evidence_bundle(session, candidate)

    # A real evidence field changed -- hash must change.
    assert changed.evidence_semantic_sha256 != first.evidence_semantic_sha256


def test_evidence_bundle_serialization_round_trip_loses_no_fields(session_factory) -> None:
    _project_id, episode_id, beat_id = _seed_episode(session_factory)
    with session_factory() as session:
        clip = Clip(episode_id=episode_id, beat_id=beat_id, clip_index=1)
        session.add(clip)
        session.flush()
        candidate = Candidate(
            clip_id=clip.id, candidate_number=1, rejection_reason="UNEXPECTED_SPEECH_DETECTED",
        )
        session.add(candidate)
        session.commit()
        candidate_id = candidate.id

    with session_factory() as session:
        candidate = session.get(Candidate, candidate_id)
        bundle = build_production_quality_evidence_bundle(session, candidate)

    from h3_studio.production.evidence_bundle import ProductionQualityEvidenceBundle

    dumped = bundle.model_dump(mode="json")
    reparsed = ProductionQualityEvidenceBundle.model_validate(dumped)
    assert reparsed.model_dump(mode="json") == dumped
    assert reparsed.evidence_semantic_sha256 == bundle.evidence_semantic_sha256
    assert reparsed.failure.normalized_failure_code == "UNEXPECTED_SPEECH_DETECTED"


def test_reject_reroll_approve_lineage_reconstructs_from_ids_only(session_factory) -> None:
    """LF2-R4T-F14-Q4 sec.16/17/32: A rejected -> B reroll -> B approved ->
    canonical. Evidence must prove this strictly from parent_candidate_id/
    retry_action/canonical_candidate_id -- never from creation timestamps."""
    _project_id, episode_id, beat_id = _seed_episode(session_factory)
    with session_factory() as session:
        clip = Clip(episode_id=episode_id, beat_id=beat_id, clip_index=1)
        session.add(clip)
        session.flush()
        candidate_a = Candidate(
            clip_id=clip.id, candidate_number=1, status=CandidateStatus.REJECTED,
            rejection_reason="UNEXPECTED_SPEECH_DETECTED",
        )
        session.add(candidate_a)
        session.flush()
        candidate_b = Candidate(
            clip_id=clip.id, candidate_number=2, status=CandidateStatus.APPROVED,
            parent_candidate_id=candidate_a.id, retry_action=RetryAction.REROLL,
            latent_path="fake/latent.safetensors",
        )
        session.add(candidate_b)
        session.flush()
        clip.status = ClipStatus.ACCEPTED
        clip.canonical_candidate_id = candidate_b.id
        session.commit()
        candidate_a_id, candidate_b_id = candidate_a.id, candidate_b.id

    with session_factory() as session:
        candidate_a = session.get(Candidate, candidate_a_id)
        candidate_b = session.get(Candidate, candidate_b_id)
        bundle_a = build_production_quality_evidence_bundle(session, candidate_a)
        bundle_b = build_production_quality_evidence_bundle(session, candidate_b)

    # A: rejected, never canonical -- the clip's canonical status IS
    # resolved (it's B), so this is a confirmed False, not an ambiguous
    # None: we know for certain A did not become canonical.
    assert bundle_a.disposition.status == "REJECTED"
    assert bundle_a.disposition.canonical_promotion_result is False

    # B: lineage points at A by ID, retry action observed (not recomputed),
    # B is the real canonical promotion.
    assert bundle_b.lineage.parent_candidate_id == str(candidate_a_id)
    assert bundle_b.routing.observed_retry_action == "REROLL"
    assert bundle_b.routing.speaker_fix_used is False
    assert bundle_b.disposition.canonical_promotion_result is True

    # Rejected Candidate A must never appear as any canonical/previous
    # source anywhere in B's evidence.
    assert str(candidate_a_id) != bundle_b.lineage.previous_canonical_candidate_id
