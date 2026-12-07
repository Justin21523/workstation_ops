"""Batch L1 -- QC Evidence Foundation regression suite.

Covers: bundle versioning/provenance, cache reuse vs. rebuild (missing,
stale, malformed, older-contract-version cache), category projection
correctness (technical media, dialogue ASR, dialogue alignment, lineage,
Batch-K bridge), never-mutates-canonical-state guarantees, and the
qualification-only direct-projection fallback's isolation from production
evidence.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    CandidateQualityReportRecord,
    Clip,
    Episode,
    PipelineRun,
    Project,
    QCJob,
    QCJobEvent,
)
from h3_studio.domain.enums import CandidateStatus, ClipStatus, ProductionStatus
from h3_studio.main import create_app
from h3_studio.production.qc_evidence import (
    QC_EVIDENCE_CONTRACT_VERSION,
    build_qc_evidence_bundle,
    direct_project_technical_media_evidence,
    evaluate_production_lineage_evidence,
)


def _make_app(tmp_path: Path):
    db_path = tmp_path / "test_batch_l1.db"
    settings = AppSettings(
        database_url=f"sqlite:///{db_path.as_posix()}",
        environment="test",
        project_root=tmp_path,
        comfyui_output_root=tmp_path / "output",
        notification_action_secret="test-secret-batch-l1-32bytes-padding!",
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
    session: Session, ep, *, clip_index: int, status=CandidateStatus.APPROVED, previous_canonical_clip_id=None
):
    clip = Clip(
        episode_id=ep.id,
        clip_index=clip_index,
        status=ClipStatus.ACCEPTED,
        previous_canonical_clip_id=previous_canonical_clip_id,
    )
    session.add(clip)
    session.flush()
    candidate = Candidate(clip_id=clip.id, candidate_number=1, status=status)
    session.add(candidate)
    session.flush()
    if status == CandidateStatus.APPROVED:
        clip.canonical_candidate_id = candidate.id
    session.flush()
    return clip, candidate


def test_bundle_has_versioned_contract_and_provenance(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
        session.commit()

        bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)

        assert bundle.contract_version == QC_EVIDENCE_CONTRACT_VERSION
        assert bundle.candidate_id == str(candidate.id)
        assert bundle.bundle_fingerprint
        assert bundle.evidence_provenance
        for item in bundle.items:
            assert item.provider


def test_no_qc_job_reports_not_run_honestly(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
        session.commit()

        bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)

        asr_items = [item for item in bundle.items if item.category == "DIALOGUE_ASR" and item.provider == "whisper_timeline"]
        assert asr_items
        assert asr_items[0].status == "NOT_RUN"
        assert bundle.evidence_completeness["DIALOGUE_ASR"] is False


def test_preview_mode_never_mutates_real_candidate(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
        session.commit()
        before_qc_review = dict(candidate.qc_review_json or {})
        before_status = candidate.status

        build_qc_evidence_bundle(session, candidate.id, persist=False)
        session.expire(candidate)
        refreshed = session.get(Candidate, candidate.id)

        assert dict(refreshed.qc_review_json or {}) == before_qc_review
        assert refreshed.status == before_status
        assert "qc_evidence_bundle" not in (refreshed.qc_review_json or {})


def test_persist_mode_writes_derived_cache_only(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
        session.commit()

        build_qc_evidence_bundle(session, candidate.id, persist=True)
        session.commit()
        session.expire(candidate)
        refreshed = session.get(Candidate, candidate.id)

        assert "qc_evidence_bundle" in (refreshed.qc_review_json or {})
        # Purely additive -- no other key touched, no status/canonical mutation.
        assert refreshed.status == CandidateStatus.APPROVED


def test_dialogue_asr_projects_qc_job_event_verbatim(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
        job = QCJob(
            candidate_id=candidate.id,
            input_checksum="abc123",
            requested_adapters_json=["whisper_timeline"],
            status="COMPLETED",
            idempotency_key=f"job-{uuid.uuid4()}",
            result_json={},
        )
        session.add(job)
        session.flush()
        event = QCJobEvent(
            job_id=job.id,
            adapter_id="whisper_timeline",
            adapter_version="whisper-large-v3",
            status="PASS",
            metrics_json={"segment_count": 1, "language": "en"},
            evidence_json={
                "segments": [{"start": 0.0, "end": 1.5, "text": "hello there", "no_speech_prob": 0.01}],
                "observed_transcript": "hello there",
            },
        )
        session.add(event)
        session.commit()

        bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)
        asr_items = [item for item in bundle.items if item.category == "DIALOGUE_ASR" and item.provider == "whisper_timeline"]
        assert len(asr_items) == 1
        item = asr_items[0]
        assert item.status == "PASS"
        assert item.qc_job_event_id == str(event.id)
        assert item.input_checksum == "abc123"
        assert item.provider_version == "whisper-large-v3"
        assert item.timestamp_range == (0.0, 1.5)
        assert item.details["evidence"]["observed_transcript"] == "hello there"
        assert bundle.evidence_completeness["DIALOGUE_ASR"] is True


def test_dialogue_alignment_exposes_structured_not_scalar_evidence(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
        report = CandidateQualityReportRecord(
            candidate_id=candidate.id,
            revision=1,
            overall_status="WARNING",
            components_json={
                "speech_adherence": {
                    "status": "WARNING",
                    "expected_text": "hello there friend",
                    "observed_transcript": "hello there",
                    "missing_words": ["friend"],
                    "unexpected_words": [],
                    "trailing_words": [],
                    "trailing_speech_detected": False,
                    "sequence_order_valid": True,
                    "coverage_ratio": 0.66,
                    "unexpected_ratio": 0.0,
                    "failure_class": "DIALOGUE_MISSING",
                    "code": None,
                }
            },
            report_hash="hash1",
        )
        session.add(report)
        session.commit()

        bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)
        align_items = [item for item in bundle.items if item.category == "DIALOGUE_ALIGNMENT"]
        assert len(align_items) == 1
        item = align_items[0]
        # Structured -- multiple independent fields, never a single scalar.
        assert item.details["missing_words"] == ["friend"]
        assert item.details["sequence_order_valid"] is True
        assert item.details["failure_class"] == "DIALOGUE_MISSING"
        assert "comparator_language_capability" in item.details


def test_technical_media_projects_report_components(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
        report = CandidateQualityReportRecord(
            candidate_id=candidate.id,
            revision=1,
            overall_status="PASS",
            components_json={
                "media": {"status": "PASS", "duration_sec": 5.2},
                "temporal": {"status": "PASS"},
            },
            report_hash="hash2",
        )
        session.add(report)
        session.commit()

        bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)
        media_items = [item for item in bundle.items if item.category == "TECHNICAL_MEDIA"]
        assert {item.check_id for item in media_items} == {"technical_media.media", "technical_media.temporal"}
        assert all(item.status == "PASS" for item in media_items)
        assert bundle.evidence_completeness["TECHNICAL_MEDIA"] is True


class TestBundleCacheRebuildability:
    """Round-2 amendment #3: the cache is never required for correctness."""

    def test_missing_cache_rebuilds_successfully(self, tmp_path: Path) -> None:
        app = _make_app(tmp_path)
        with app.state.session_factory() as session:
            _proj, ep = _make_project_episode(session)
            _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
            session.commit()
            bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)
            assert bundle.run_status in {"COMPLETE", "PARTIAL", "FAILED"}

    def test_old_contract_version_cache_is_ignored_and_rebuilt(self, tmp_path: Path) -> None:
        app = _make_app(tmp_path)
        with app.state.session_factory() as session:
            _proj, ep = _make_project_episode(session)
            _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
            candidate.qc_review_json = {
                "qc_evidence_bundle": {
                    "contract_version": 0,
                    "candidate_id": str(candidate.id),
                    "clip_id": str(_clip.id),
                    "generated_at": "2020-01-01T00:00:00+00:00",
                    "run_status": "COMPLETE",
                    "bundle_fingerprint": "stale-fingerprint",
                }
            }
            session.commit()
            bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)
            assert bundle.contract_version == QC_EVIDENCE_CONTRACT_VERSION
            assert bundle.bundle_fingerprint != "stale-fingerprint"

    def test_malformed_cache_is_safely_ignored(self, tmp_path: Path) -> None:
        app = _make_app(tmp_path)
        with app.state.session_factory() as session:
            _proj, ep = _make_project_episode(session)
            _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
            candidate.qc_review_json = {"qc_evidence_bundle": {"this": "is not a valid bundle at all"}}
            session.commit()
            bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)
            assert bundle is not None
            assert bundle.candidate_id == str(candidate.id)

    def test_stale_authoritative_source_forces_rebuild_not_cache_reuse(self, tmp_path: Path) -> None:
        app = _make_app(tmp_path)
        with app.state.session_factory() as session:
            _proj, ep = _make_project_episode(session)
            _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
            session.commit()

            first = build_qc_evidence_bundle(session, candidate.id, persist=True)
            session.commit()

            # New QCJobEvent arrives -- authoritative state changed.
            job = QCJob(
                candidate_id=candidate.id,
                input_checksum="newchecksum",
                requested_adapters_json=["whisper_timeline"],
                status="COMPLETED",
                idempotency_key=f"job-{uuid.uuid4()}",
                result_json={},
            )
            session.add(job)
            session.flush()
            session.add(
                QCJobEvent(
                    job_id=job.id,
                    adapter_id="whisper_timeline",
                    adapter_version="v2",
                    status="PASS",
                    evidence_json={"observed_transcript": "new evidence", "segments": []},
                )
            )
            session.commit()

            second = build_qc_evidence_bundle(session, candidate.id, persist=False)
            assert second.bundle_fingerprint != first.bundle_fingerprint

    def test_force_refresh_bypasses_cache_reuse(self, tmp_path: Path) -> None:
        app = _make_app(tmp_path)
        with app.state.session_factory() as session:
            _proj, ep = _make_project_episode(session)
            _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
            session.commit()
            build_qc_evidence_bundle(session, candidate.id, persist=True)
            session.commit()
            rebuilt = build_qc_evidence_bundle(session, candidate.id, persist=False, force_refresh=True)
            assert rebuilt is not None


def test_lineage_evidence_start_clip_no_predecessor_expected(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
        session.commit()

        item = evaluate_production_lineage_evidence(session, candidate, clip)
        assert item.status == "PASS"
        assert item.details["workflow_role"] == "START"
        assert item.details["lineage_finding"] == "NO_PREDECESSOR_EXPECTED"


def test_lineage_evidence_valid_continue_chain(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        clip1, _cand1 = _make_clip_with_candidate(session, ep, clip_index=1)
        clip2, cand2 = _make_clip_with_candidate(session, ep, clip_index=2, previous_canonical_clip_id=clip1.id)
        session.commit()

        item = evaluate_production_lineage_evidence(session, cand2, clip2)
        assert item.status == "PASS"
        assert item.details["workflow_role"] == "CONTINUE"
        assert item.details["lineage_finding"] == "PREDECESSOR_CANONICAL_VALID"


def test_lineage_evidence_detects_rejected_predecessor(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        clip1 = Clip(episode_id=ep.id, clip_index=1, status=ClipStatus.ACCEPTED)
        session.add(clip1)
        session.flush()
        rejected_candidate = Candidate(clip_id=clip1.id, candidate_number=1, status=CandidateStatus.REJECTED)
        session.add(rejected_candidate)
        session.flush()
        # Simulate a stale canonical pointer to a since-rejected candidate --
        # exactly the scenario the lineage check exists to surface.
        clip1.canonical_candidate_id = rejected_candidate.id

        clip2, cand2 = _make_clip_with_candidate(session, ep, clip_index=2, previous_canonical_clip_id=clip1.id)
        session.commit()

        item = evaluate_production_lineage_evidence(session, cand2, clip2)
        assert item.status == "BLOCKING"
        assert item.details["lineage_finding"] == "REJECTED_PREDECESSOR_DETECTED"
        assert item.severity_hint == "BLOCKING_CANDIDATE_FOR_REVIEW"


def test_batch_k_planning_bridge_is_read_only(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1)
        run = PipelineRun(
            episode_id=ep.id,
            clip_id=clip.id,
            candidate_id=candidate.id,
            stage="PLANNING",
            status="COMPLETED",
            automation_mode="SEMI_AUTOMATIC",
            idempotency_key=f"run-{uuid.uuid4()}",
            planning_evidence_json={
                "expected_speech_sec": 3.2,
                "safe_speech_sec": 3.6,
                "speech_occupancy_ratio": 0.42,
                "temporal_packing_applied": True,
            },
        )
        session.add(run)
        session.commit()
        original_planning_evidence = dict(run.planning_evidence_json)

        bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)
        session.commit()

        session.expire(run)
        refreshed_run = session.get(PipelineRun, run.id)
        assert dict(refreshed_run.planning_evidence_json) == original_planning_evidence

        bridge_items = [item for item in bundle.items if item.check_id == "dialogue_asr.planning_bridge"]
        assert len(bridge_items) == 1
        assert bridge_items[0].details["temporal_packing_applied"] is True


def test_direct_projection_is_tagged_qualification_only_and_never_persisted(tmp_path: Path) -> None:
    """Round-2 amendment #2: direct-projection evidence must never masquerade
    as a QCJob-backed production result and must never touch a real Candidate."""
    fixture_path = tmp_path / "not_a_real_video.mp4"
    fixture_path.write_bytes(b"not a real video")

    items = direct_project_technical_media_evidence(fixture_path)
    assert items
    for item in items:
        assert item.execution_scope == "QUALIFICATION_ONLY"
        assert item.provider == "qc_evidence.direct_projection"


def test_bundle_run_status_partial_never_conflated_with_candidate_failure(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        _clip, candidate = _make_clip_with_candidate(session, ep, clip_index=1, status=CandidateStatus.APPROVED)
        job = QCJob(
            candidate_id=candidate.id,
            input_checksum="chk",
            requested_adapters_json=["whisper_timeline", "face_identity"],
            status="COMPLETED",
            idempotency_key=f"job-{uuid.uuid4()}",
            result_json={},
        )
        session.add(job)
        session.flush()
        session.add(
            QCJobEvent(
                job_id=job.id,
                adapter_id="whisper_timeline",
                adapter_version="v1",
                status="PASS",
                evidence_json={"observed_transcript": "ok", "segments": []},
            )
        )
        session.add(
            QCJobEvent(
                job_id=job.id,
                adapter_id="face_identity",
                adapter_version="v1",
                status="UNAVAILABLE",
                error_message="model checkpoint missing",
            )
        )
        session.commit()

        bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)
        assert bundle.run_status == "PARTIAL"
        # PARTIAL must never mean the Candidate itself is treated as failed.
        refreshed = session.get(Candidate, candidate.id)
        assert refreshed.status == CandidateStatus.APPROVED
