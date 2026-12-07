"""Batch L1 -- QC Evidence Foundation.

This module is a normalizing, aggregating PROJECTION over the existing QC
subsystem. It is deliberately NOT a second evidence-writing authority: it
never enqueues a ``QCJob``, never runs an ML adapter in-process, never
mutates ``Candidate.status``/``canonical_candidate_id``, and (in the normal
``persist=True`` production path) only mirrors an additive, derived cache
key onto ``Candidate.qc_review_json["qc_evidence_bundle"]``.

QC AUTHORITY MAP
=================
Traced empirically this batch against ``production/qc_jobs.py``,
``qc/worker.py``, ``qc/inference_runner.py`` and ``db/models.py`` -- not
assumed. Repository truth, not this comment, is authoritative if the two
ever diverge; keep this map in sync with the code.

- **PROVIDER EXECUTION AUTHORITY** -- ``QCJob`` + ``QCJobEvent``. ``QCJobEvent``
  is the durable, append-only, per-adapter raw-evidence table
  (``evidence_json``/``metrics_json``/``adapter_version``/``model_artifact_id``).
  For Whisper, ``adapter_id == "whisper_timeline"``; its ``evidence_json``
  holds the raw ``segments`` (start/end/text/no_speech_prob/avg_logprob) and
  ``observed_transcript`` -- this is the ONE place raw ASR evidence survives.
  ``QCJob.result_json["adapter_results"]`` duplicates the same raw payload at
  the job level (not a second authority, just an embedded copy).
- **AGGREGATE DURABLE QUALITY RECORD** -- ``CandidateQualityReportRecord``.
  Holds only *derived* components (e.g. ``speech_adherence``, computed by
  ``post_render_quality.speech_quality``/``candidate_quality_report``) plus
  ``overall_status``/``report_hash``. Never the raw per-adapter evidence.
- **PRODUCTION PLANNING AUTHORITY** -- ``PipelineRun.planning_evidence_json``
  (Batch K). Resolved via the exact FK-match pattern
  ``evidence_bundle.py::_resolve_planning_evidence`` already uses.
- **CANONICAL STATE AUTHORITY** -- the ``Clip.canonical_candidate_id`` FK
  column, written exactly once per promotion by
  ``production.candidate_approval.commit_verified_candidate_approval``
  (sets ``candidate.status = APPROVED``, ``clip.status = ACCEPTED``,
  ``clip.canonical_candidate``, ``episode.last_canonical_clip``), and
  re-verified (never redecided) by
  ``domain.invariants.validate_canonical_candidate`` (intrinsic check only:
  same clip + ``APPROVED`` status).
- **CONTINUATION / PREDECESSOR AUTHORITY** -- a separate, extrinsic,
  mechanism-aware authority: ``domain.invariants.resolve_continuation_source``
  (walks ``Clip.previous_canonical_clip_id`` -> previous Clip's
  ``canonical_candidate_id``, re-checks ``validate_canonical_candidate``,
  then calls ``validate_continuation_source`` to confirm the resolved
  candidate actually carries the artifacts -- latent/video -- the
  *selected* continuation mechanism needs, plus the raw-audio-continuation
  fail-closed restriction check). Distinct from canonical STATE authority
  above: a Candidate can be validly canonical while still being unsuitable
  as a continuation source for a given mechanism.
- **WORKFLOW ROLE AUTHORITY** -- ``production.workflow_selection
  .role_for_candidate`` is a SEPARATE, DISTINCT authority (workflow-role
  selection only: START/CONTINUE/SPEAKER_FIX from ``clip_index``/
  ``retry_action``/``scene_transition_mode``). It performs no DB access, no
  canonical/predecessor validation, and must NEVER be conflated with
  canonical-state or continuation authority above -- this module uses it
  only to *label* the resolved role on lineage evidence, never as a
  validity check in its own right.
  ``production.next_target.NextProductionTarget``/``ProductionTarget`` is
  likewise not an authority: it is an ephemeral, non-persisted snapshot
  that reads canonical state via ``production.episode_resume
  .resolve_episode_resume_point`` and reads workflow role via
  ``resolve_candidate_workflow`` -- it never writes or independently
  derives either.
- **REVIEW JSON** (``Candidate.qc_review_json``) -- derived/convenience
  mirror only. ``qc_jobs.py::complete_qc_job`` copies ``job.result_json``
  (raw!) into ``qc_review_json["advanced"]`` and the *derived* merged report
  into ``qc_review_json["candidate_quality_report"]`` -- so raw evidence is
  technically reachable through this mirror too, but it is never the
  authoritative source of truth and must never be treated as one.
- **ARTIFACT_SET_JSON** -- derived mirror only. ``whisper_transcript`` there
  is a flat ``observed_transcript`` *string*, never raw segments/timestamps
  (kept so it survives a delivery-audio rewrite -- see qc_jobs.py comments).
- **QCEvidenceBundle** (this module) -- normalized projection/read model
  only. Batch M/N must read evidence through here, but this module itself
  always resolves back to the authorities above; it invents nothing.

Caching contract (see ``build_qc_evidence_bundle``): the bundle cached at
``qc_review_json["qc_evidence_bundle"]`` is a derived, non-authoritative,
freely-rebuildable snapshot. A missing, stale, malformed, or
older-contract-version cache is never a correctness problem -- the bundle
is always reconstructible from the authorities above, and a newer
``QCJobEvent``/``CandidateQualityReportRecord`` always wins over any cached
snapshot.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    CandidateQualityReportRecord,
    Clip,
    PipelineRun,
    QCJob,
    QCJobEvent,
)
from h3_studio.domain.invariants import DomainInvariantError, validate_canonical_candidate
from h3_studio.production.qc_semantic_evidence import (
    ActualEndingEvidence,
    EvidenceConflict,
    build_actual_ending_evidence,
    build_continuity_role_evidence,
    build_diarization_evidence,
    build_speaker_mouth_evidence,
    build_visual_identity_observation,
    build_visual_quality_evidence,
    build_voice_identity_observation,
    detect_identity_vlm_conflict,
    detect_lipsync_facetrack_conflict,
    resolve_expected_character_identities,
    resolve_scene_transition_mode,
)
from h3_studio.production.workflow_selection import WorkflowSelectionError, role_for_candidate

QC_EVIDENCE_CONTRACT_VERSION = 1

QCEvidenceCategory = Literal[
    "TECHNICAL_MEDIA",
    "AUDIO",
    "DIALOGUE_ASR",
    "DIALOGUE_ALIGNMENT",
    "FACE_IDENTITY",
    "VOICE_IDENTITY",
    "SPEAKER_IDENTITY",
    "LIP_SYNC",
    "VISUAL_CONTINUITY",
    "PRODUCTION_LINEAGE",
    # Batch L2 additions -- semantic/multimodal evidence categories.
    "SPEAKER_MOUTH",
    "VISUAL_QUALITY",
    "NARRATIVE",
    # Batch L2.6C addition -- cross-clip temporal continuity/scene-boundary.
    "TEMPORAL_CONTINUITY",
]

ALL_CATEGORIES: tuple[QCEvidenceCategory, ...] = (
    "TECHNICAL_MEDIA",
    "AUDIO",
    "DIALOGUE_ASR",
    "DIALOGUE_ALIGNMENT",
    "FACE_IDENTITY",
    "VOICE_IDENTITY",
    "SPEAKER_IDENTITY",
    "LIP_SYNC",
    "VISUAL_CONTINUITY",
    "PRODUCTION_LINEAGE",
    "SPEAKER_MOUTH",
    "VISUAL_QUALITY",
    "NARRATIVE",
    "TEMPORAL_CONTINUITY",
)

# Batch L2: INSUFFICIENT_EVIDENCE is distinct from both a passing result and
# a hard failure -- it means the observation could not be made (occlusion,
# offscreen, too-short sample, uncalibrated fusion), not that identity/voice
# was confirmed wrong. See qc_semantic_evidence.py sections 10/13/16.
QCEvidenceStatus = Literal[
    "PASS", "WARNING", "BLOCKING", "UNAVAILABLE", "NOT_RUN", "ERROR", "INSUFFICIENT_EVIDENCE"
]
QCEvidenceMethod = Literal["DETERMINISTIC", "MODEL_BASED"]
# Amendment (round 2, #2): qualification-only direct-projection evidence
# must be visibly tagged and must never be mistaken for a normal,
# QCJob-backed production result.
QCExecutionScope = Literal["PRODUCTION", "QUALIFICATION_ONLY"]

# Provider name reserved for the qualification-only direct-projection
# fallback (see ``direct_project_technical_media_evidence`` below). Never
# used for a QCJob-backed production item.
DIRECT_PROJECTION_PROVIDER = "qc_evidence.direct_projection"

_ADAPTER_TO_CATEGORY: dict[str, QCEvidenceCategory] = {
    "whisper_timeline": "DIALOGUE_ASR",
    "face_identity": "FACE_IDENTITY",
    "voice_embedding": "VOICE_IDENTITY",
    "speaker_diarization": "SPEAKER_IDENTITY",
    "lip_sync": "LIP_SYNC",
    "visual_continuity": "VISUAL_CONTINUITY",
}

_STATUS_FROM_ADAPTER_STATUS: dict[str, QCEvidenceStatus] = {
    "PASS": "PASS",
    "PASS_WITH_WARNING": "WARNING",
    "FAIL": "BLOCKING",
    "REVIEW_REQUIRED": "WARNING",
    "UNAVAILABLE": "UNAVAILABLE",
}

_METHOD_BY_ADAPTER: dict[str, QCEvidenceMethod] = {
    "whisper_timeline": "MODEL_BASED",
    "face_identity": "MODEL_BASED",
    "voice_embedding": "MODEL_BASED",
    "speaker_diarization": "MODEL_BASED",
    "lip_sync": "MODEL_BASED",
    "visual_continuity": "MODEL_BASED",
}


class QCEvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    check_id: str
    category: QCEvidenceCategory
    provider: str
    provider_version: str | None = None
    model_artifact_id: str | None = None
    qc_job_id: str | None = None
    qc_job_event_id: str | None = None
    input_checksum: str | None = None
    method: QCEvidenceMethod
    execution_scope: QCExecutionScope = "PRODUCTION"
    observed_value: Any = None
    expected_value: Any = None
    normalized_score: float | None = None
    confidence: float | None = None
    # Advisory only -- a signal for a *future* decision policy (Batch M).
    # This module never turns a severity_hint into a Candidate-state change.
    severity_hint: Literal["INFO", "WARNING", "BLOCKING_CANDIDATE_FOR_REVIEW"] | None = None
    status: QCEvidenceStatus
    timestamp_range: tuple[float, float] | None = None
    source_artifacts: tuple[str, ...] = ()
    details: dict[str, Any] = Field(default_factory=dict)
    error_reason: str | None = None


class QCEvidenceBundle(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: int = QC_EVIDENCE_CONTRACT_VERSION
    candidate_id: str
    clip_id: str
    generated_at: str
    # Execution status only -- never a quality verdict. PARTIAL means "some
    # evidence valid, some provider unavailable/failed", not "bad Candidate".
    run_status: Literal["COMPLETE", "PARTIAL", "FAILED"]
    evidence_completeness: dict[str, bool] = Field(default_factory=dict)
    provider_failures: tuple[dict[str, Any], ...] = ()
    items: tuple[QCEvidenceItem, ...] = ()
    evidence_provenance: dict[str, str] = Field(default_factory=dict)
    # The exact authoritative identities (QCJob ids/checksums/report hash/
    # lineage+planning fingerprints) this bundle was projected from -- lets
    # a caller prove staleness/freshness without recomputing everything.
    authoritative_sources: dict[str, Any] = Field(default_factory=dict)
    bundle_fingerprint: str = ""
    # Batch L2: preserved, never auto-resolved cross-provider disagreements
    # (Section 29) -- e.g. a deterministic identity match vs. a VLM
    # identity-consistency observation. Batch M decides how much weight
    # each provider gets; this module only records that a conflict exists.
    conflicts: tuple[EvidenceConflict, ...] = ()
    # Batch L2 Section 28: observational only. NEVER copied into
    # Clip.actual_ending_state_json by this module or any of its callers.
    actual_ending_evidence: ActualEndingEvidence | None = None


def _stable_hash(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _resolve_latest_qc_job(session: Session, candidate_id: Any) -> QCJob | None:
    return session.scalar(
        select(QCJob)
        .where(QCJob.candidate_id == candidate_id, QCJob.status == "COMPLETED")
        .order_by(QCJob.completed_at.desc().nulls_last(), QCJob.created_at.desc())
    )


def _resolve_latest_event(session: Session, job_id: Any, adapter_id: str) -> QCJobEvent | None:
    return session.scalar(
        select(QCJobEvent)
        .where(QCJobEvent.job_id == job_id, QCJobEvent.adapter_id == adapter_id)
        .order_by(QCJobEvent.created_at.desc())
    )


def _resolve_quality_report(session: Session, candidate_id: Any) -> CandidateQualityReportRecord | None:
    return session.scalar(
        select(CandidateQualityReportRecord)
        .where(CandidateQualityReportRecord.candidate_id == candidate_id)
        .order_by(CandidateQualityReportRecord.revision.desc())
    )


def _resolve_pipeline_run(session: Session, candidate_id: Any) -> PipelineRun | None:
    # Mirrors evidence_bundle.py::_resolve_planning_evidence exactly: never
    # "latest PipelineRun" globally, only an exact candidate_id FK match.
    return session.scalar(
        select(PipelineRun)
        .where(PipelineRun.candidate_id == candidate_id)
        .order_by(PipelineRun.completed_at.desc().nulls_last(), PipelineRun.started_at.desc().nulls_last())
    )


def _adapter_event_item(
    event: QCJobEvent,
    job: QCJob,
    *,
    category: QCEvidenceCategory,
) -> QCEvidenceItem:
    status = _STATUS_FROM_ADAPTER_STATUS.get(event.status, "UNAVAILABLE")
    return QCEvidenceItem(
        check_id=f"{category.lower()}.{event.adapter_id}",
        category=category,
        provider=event.adapter_id,
        provider_version=event.adapter_version,
        model_artifact_id=str(event.model_artifact_id) if event.model_artifact_id else None,
        qc_job_id=str(job.id),
        qc_job_event_id=str(event.id),
        input_checksum=job.input_checksum,
        method=_METHOD_BY_ADAPTER.get(event.adapter_id, "MODEL_BASED"),
        observed_value=event.evidence_json.get("observed_transcript") if event.adapter_id == "whisper_timeline" else None,
        normalized_score=event.score,
        status=status,
        source_artifacts=(f"qc_job_event:{event.id}",),
        details={"metrics": dict(event.metrics_json or {}), "evidence": dict(event.evidence_json or {})},
        error_reason=event.error_message,
    )


def _dialogue_asr_items(
    session: Session, candidate: Candidate, job: QCJob | None
) -> tuple[list[QCEvidenceItem], dict[str, Any], bool]:
    """DIALOGUE_ASR: project the durable ``QCJobEvent`` row for the
    ``whisper_timeline`` adapter -- the one authoritative raw-ASR source."""
    if job is None:
        item = QCEvidenceItem(
            check_id="dialogue_asr.whisper_timeline",
            category="DIALOGUE_ASR",
            provider="whisper_timeline",
            method="MODEL_BASED",
            status="NOT_RUN",
            error_reason="QC worker has not processed this Candidate",
        )
        return [item], {}, False
    event = _resolve_latest_event(session, job.id, "whisper_timeline")
    if event is None:
        item = QCEvidenceItem(
            check_id="dialogue_asr.whisper_timeline",
            category="DIALOGUE_ASR",
            provider="whisper_timeline",
            method="MODEL_BASED",
            status="NOT_RUN",
            qc_job_id=str(job.id),
            input_checksum=job.input_checksum,
            error_reason="whisper_timeline adapter was not part of the requested adapter set",
        )
        return [item], {}, False
    item = _adapter_event_item(event, job, category="DIALOGUE_ASR")
    segments = event.evidence_json.get("segments")
    if isinstance(segments, list) and segments:
        first = segments[0]
        last = segments[-1]
        with contextlib.suppress(TypeError, ValueError):
            item = item.model_copy(
                update={
                    "timestamp_range": (float(first.get("start", 0.0)), float(last.get("end", 0.0))),
                }
            )
    identity = {
        "qc_job_id": str(job.id),
        "qc_job_event_id": str(event.id),
        "adapter_version": event.adapter_version,
        "model_artifact_id": str(event.model_artifact_id) if event.model_artifact_id else None,
        "input_checksum": job.input_checksum,
    }
    return [item], identity, event.status != "UNAVAILABLE"


def _dialogue_alignment_items(
    candidate: Candidate, report: CandidateQualityReportRecord | None
) -> tuple[list[QCEvidenceItem], dict[str, Any], bool]:
    """DIALOGUE_ALIGNMENT: project the already-computed, already-structured
    ``speech_adherence`` component (missing/unexpected/trailing words,
    order validity, failure_class) -- never collapsed to a single scalar."""
    components = dict(report.components_json or {}) if report is not None else {}
    speech = components.get("speech_adherence")
    if not isinstance(speech, dict) or not speech:
        item = QCEvidenceItem(
            check_id="dialogue_alignment.word_comparator",
            category="DIALOGUE_ALIGNMENT",
            provider="quality_contracts.compare_transcript",
            provider_version="v1",
            method="DETERMINISTIC",
            status="NOT_RUN",
            error_reason="no speech_adherence component recorded yet",
        )
        return [item], {}, False
    status_map: dict[str, QCEvidenceStatus] = {"PASS": "PASS", "WARNING": "WARNING", "BLOCKING": "BLOCKING"}
    item = QCEvidenceItem(
        check_id="dialogue_alignment.word_comparator",
        category="DIALOGUE_ALIGNMENT",
        provider="quality_contracts.compare_transcript",
        provider_version="v1",
        method="DETERMINISTIC",
        status=status_map.get(str(speech.get("status")), "UNAVAILABLE"),
        observed_value=speech.get("observed_transcript"),
        expected_value=speech.get("expected_text"),
        details={
            "missing_words": speech.get("missing_words"),
            "unexpected_words": speech.get("unexpected_words"),
            "trailing_words": speech.get("trailing_words"),
            "trailing_speech_detected": speech.get("trailing_speech_detected"),
            "sequence_order_valid": speech.get("sequence_order_valid"),
            "coverage_ratio": speech.get("coverage_ratio"),
            "unexpected_ratio": speech.get("unexpected_ratio"),
            "failure_class": speech.get("failure_class"),
            # Honest capability disclosure (amendment: language-aware
            # comparison design) -- only an English word-tokenizer
            # comparator exists today; no CER/other-language metric.
            "comparator_language_capability": "en-word-tokenizer-only",
        },
        error_reason=speech.get("code"),
    )
    identity = {"report_hash": report.report_hash if report is not None else None}
    return [item], identity, True


def _technical_media_items(
    report: CandidateQualityReportRecord | None,
) -> tuple[list[QCEvidenceItem], dict[str, Any], bool]:
    components = dict(report.components_json or {}) if report is not None else {}
    items: list[QCEvidenceItem] = []
    any_present = False
    for key in ("media", "temporal"):
        component = components.get(key)
        if not isinstance(component, dict) or not component:
            items.append(
                QCEvidenceItem(
                    check_id=f"technical_media.{key}",
                    category="TECHNICAL_MEDIA",
                    provider="post_render_quality.py",
                    method="DETERMINISTIC",
                    status="NOT_RUN",
                    error_reason=f"no {key} component recorded yet",
                )
            )
            continue
        any_present = True
        raw_status = str(component.get("status", "NOT_EVALUATED"))
        status_map: dict[str, QCEvidenceStatus] = {
            "PASS": "PASS",
            "WARNING": "WARNING",
            "BLOCKING": "BLOCKING",
            "NOT_EVALUATED": "UNAVAILABLE",
        }
        items.append(
            QCEvidenceItem(
                check_id=f"technical_media.{key}",
                category="TECHNICAL_MEDIA",
                provider="post_render_quality.py",
                method="DETERMINISTIC",
                status=status_map.get(raw_status, "UNAVAILABLE"),
                details=component,
                error_reason=component.get("code"),
            )
        )
    identity = {"report_hash": report.report_hash if report is not None else None}
    return items, identity, any_present


def _audio_items(report: CandidateQualityReportRecord | None) -> tuple[list[QCEvidenceItem], dict[str, Any], bool]:
    """AUDIO: honest reporting -- no standalone "audio" adapter/component
    exists in the current pipeline (audio_policy's silence classification
    is folded into the ``speech_adherence`` component for silent Clips,
    not surfaced as its own component). Report this capability limitation
    plainly instead of fabricating an independent audio evidence item."""
    components = dict(report.components_json or {}) if report is not None else {}
    speech = components.get("speech_adherence")
    if isinstance(speech, dict) and speech.get("classification"):
        item = QCEvidenceItem(
            check_id="audio.silence_classification",
            category="AUDIO",
            provider="audio_policy.py (via speech_adherence component)",
            method="DETERMINISTIC",
            status="PASS" if speech.get("status") != "BLOCKING" else "BLOCKING",
            details={"classification": speech.get("classification")},
        )
        return [item], {"report_hash": report.report_hash if report is not None else None}, True
    item = QCEvidenceItem(
        check_id="audio.standalone_check",
        category="AUDIO",
        provider="audio_policy.py",
        method="DETERMINISTIC",
        status="UNAVAILABLE",
        error_reason="no standalone AUDIO evidence exists in the current pipeline for this Candidate",
    )
    return [item], {}, False


@dataclass(frozen=True)
class BlackFrozenFrameResult:
    black_frame_detected: bool
    frozen_frame_detected: bool
    raw_stderr_tail: str


def detect_black_and_frozen_frames(path: Path, *, timeout_sec: int = 60) -> BlackFrozenFrameResult | None:
    """New in Batch L1: genuine black-frame/frozen-frame detection using
    ffmpeg's built-in ``blackdetect``/``freezedetect`` filters.

    Honesty check performed before adding this (see plan Section 4): the
    pre-existing ``visual_continuity_quality``/``temporal_drift_quality`` in
    ``post_render_quality.py`` only compare luminance between two sampled
    frames -- they are a continuity-jump heuristic, NOT true black-frame or
    frozen-frame detection. No true detector existed, so this is a
    narrowly-scoped, cheap, deterministic addition (no new dependency --
    ffmpeg is already required by this subsystem). It is intentionally
    NOT wired into ``post_render_quality.py``'s component pipeline or
    ``candidate_quality_report``'s aggregate status -- doing so would
    change ``aggregate_quality_status``/autopilot decision behavior, which
    is explicitly out of scope for Batch L1. It is exposed only as
    additional QCEvidenceBundle evidence.
    """
    if not path.is_file():
        return None
    try:
        result = subprocess.run(
            [
                "ffmpeg", "-v", "info", "-i", str(path),
                "-vf", "blackdetect=d=0.1:pic_th=0.98,freezedetect=n=-60dB:d=0.5",
                "-an", "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
        stderr = result.stderr or ""
        return BlackFrozenFrameResult(
            black_frame_detected="black_start" in stderr,
            frozen_frame_detected="freeze_start" in stderr,
            raw_stderr_tail=stderr[-2000:],
        )
    except (OSError, subprocess.SubprocessError):
        return None


def direct_project_technical_media_evidence(path: Path) -> list[QCEvidenceItem]:
    """Qualification-only direct-projection fallback (round-2 amendment #2).

    Calls the deterministic (non-model) checks directly against a file path,
    bypassing the Candidate/QCJob lookup entirely. This exists ONLY for
    exercising technical/black-frame/frozen-frame checks against detached
    synthetic fixtures that were never run through the QC worker queue.

    Every item is tagged ``execution_scope="QUALIFICATION_ONLY"`` and
    ``provider=DIRECT_PROJECTION_PROVIDER`` so it can never be confused
    with, persisted as, or masquerade as a QCJob-backed production result.
    This function must never be called from ``build_qc_evidence_bundle``'s
    normal production path, and its output must never be written into a
    real Candidate's ``qc_review_json``.
    """
    from h3_studio.production.post_render_quality import media_quality

    items: list[QCEvidenceItem] = []
    media = media_quality(path)
    items.append(
        QCEvidenceItem(
            check_id="technical_media.direct_media_quality",
            category="TECHNICAL_MEDIA",
            provider=DIRECT_PROJECTION_PROVIDER,
            method="DETERMINISTIC",
            execution_scope="QUALIFICATION_ONLY",
            status="PASS" if media.get("status") == "PASS" else "BLOCKING",
            details=media,
            error_reason=media.get("code"),
        )
    )
    black_frozen = detect_black_and_frozen_frames(path)
    if black_frozen is not None:
        items.append(
            QCEvidenceItem(
                check_id="technical_media.direct_black_frozen_frame",
                category="TECHNICAL_MEDIA",
                provider=DIRECT_PROJECTION_PROVIDER,
                method="DETERMINISTIC",
                execution_scope="QUALIFICATION_ONLY",
                status="BLOCKING" if (black_frozen.black_frame_detected or black_frozen.frozen_frame_detected) else "PASS",
                details={
                    "black_frame_detected": black_frozen.black_frame_detected,
                    "frozen_frame_detected": black_frozen.frozen_frame_detected,
                },
            )
        )
    else:
        items.append(
            QCEvidenceItem(
                check_id="technical_media.direct_black_frozen_frame",
                category="TECHNICAL_MEDIA",
                provider=DIRECT_PROJECTION_PROVIDER,
                method="DETERMINISTIC",
                execution_scope="QUALIFICATION_ONLY",
                status="UNAVAILABLE",
                error_reason="ffmpeg blackdetect/freezedetect probe failed or file unreadable",
            )
        )
    return items


def evaluate_production_lineage_evidence(session: Session, candidate: Candidate, clip: Clip) -> QCEvidenceItem:
    """PRODUCTION_LINEAGE: the one genuinely new deterministic category.

    Purely *observes* (never raises, never redefines) exactly what
    ``domain.invariants`` and ``workflow_selection.role_for_candidate``
    already enforce pre-render. Catches ``DomainInvariantError``/
    ``WorkflowSelectionError`` as evidence instead of propagating them.
    """
    details: dict[str, Any] = {}
    status: QCEvidenceStatus = "PASS"
    error_reason: str | None = None
    severity_hint: Literal["INFO", "WARNING", "BLOCKING_CANDIDATE_FOR_REVIEW"] | None = "INFO"

    try:
        role = role_for_candidate(
            clip_index=clip.clip_index,
            retry_action=candidate.retry_action,
            scene_transition_mode=None,
        )
        details["workflow_role"] = role.value
    except WorkflowSelectionError as exc:
        details["workflow_role"] = None
        error_reason = f"WORKFLOW_ROLE_UNRESOLVED: {exc}"
        status = "ERROR"

    details["expected_previous_clip_id"] = str(clip.previous_canonical_clip_id) if clip.previous_canonical_clip_id else None

    if clip.previous_canonical_clip_id is not None:
        predecessor_clip = session.get(Clip, clip.previous_canonical_clip_id)
        if predecessor_clip is None:
            status = "BLOCKING"
            severity_hint = "BLOCKING_CANDIDATE_FOR_REVIEW"
            details["lineage_finding"] = "PREDECESSOR_CLIP_MISSING"
        else:
            details["actual_predecessor_candidate_id"] = (
                str(predecessor_clip.canonical_candidate_id) if predecessor_clip.canonical_candidate_id else None
            )
            if predecessor_clip.canonical_candidate_id is None:
                status = "WARNING"
                details["lineage_finding"] = "PREDECESSOR_HAS_NO_CANONICAL_CANDIDATE_YET"
            else:
                predecessor_candidate = session.get(Candidate, predecessor_clip.canonical_candidate_id)
                if predecessor_candidate is None:
                    status = "BLOCKING"
                    severity_hint = "BLOCKING_CANDIDATE_FOR_REVIEW"
                    details["lineage_finding"] = "PREDECESSOR_CANDIDATE_MISSING"
                else:
                    details["predecessor_status"] = predecessor_candidate.status.value
                    try:
                        validate_canonical_candidate(predecessor_clip, predecessor_candidate)
                        details["lineage_finding"] = "PREDECESSOR_CANONICAL_VALID"
                    except DomainInvariantError as exc:
                        severity_hint = "BLOCKING_CANDIDATE_FOR_REVIEW"
                        if predecessor_candidate.status.value == "REJECTED":
                            status = "BLOCKING"
                            details["lineage_finding"] = "REJECTED_PREDECESSOR_DETECTED"
                        elif predecessor_candidate.status.value in {"FAILED", "ABORTED"}:
                            status = "BLOCKING"
                            details["lineage_finding"] = "FAILED_PREDECESSOR_DETECTED"
                        else:
                            status = "BLOCKING"
                            details["lineage_finding"] = f"PREDECESSOR_INVALID: {exc}"
    else:
        details["lineage_finding"] = "NO_PREDECESSOR_EXPECTED" if clip.clip_index == 1 else "PREDECESSOR_LINK_MISSING"
        if clip.clip_index > 1:
            status = "WARNING"

    return QCEvidenceItem(
        check_id="production_lineage.canonical_chain",
        category="PRODUCTION_LINEAGE",
        provider="domain.invariants + production.workflow_selection",
        provider_version="v1",
        method="DETERMINISTIC",
        status=status,
        severity_hint=severity_hint,
        details=details,
        error_reason=error_reason,
    )


def _candidate_artifact_fingerprint(candidate: Candidate | None) -> str | None:
    """Section 32: cheap, hash-aware artifact identity -- invalidates
    whenever the Candidate row (including its video path) is updated,
    without re-reading/hashing raw video bytes on every bundle build."""
    if candidate is None:
        return None
    parts = (
        str(candidate.id), candidate.video_path or "", candidate.canonical_video_path or "",
        candidate.updated_at.isoformat() if candidate.updated_at else "",
    )
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def evaluate_temporal_continuity_evidence(session: Session, candidate: Candidate, clip: Clip) -> QCEvidenceItem:
    """TEMPORAL_CONTINUITY (Batch L2.6C): binds continuity evidence to the
    explicit, extrinsic continuation authority
    (``domain.invariants.resolve_continuation_source``'s own validation
    chain, mirrored here read-only exactly like
    ``evaluate_production_lineage_evidence`` -- never re-derives it, never
    falls back to "latest Candidate/RenderJob/artifact" (Section 4)).

    The FULL dimensional evidence (identity/spatial/motion/appearance/
    audio-boundary continuity -- see ``qc_temporal_continuity.py``)
    requires WINDOWED live inference (tail of the previous canonical,
    head of the current Candidate) through the isolated worker boundary.
    Per this module's own binding rule (never trigger a fresh model run
    from the normal bundle-build path), this function reports
    ``NOT_RUN`` for the dimensional evidence once a valid predecessor is
    bound -- real dimensional evidence is produced only by the
    qualification-only path exercising ``qc/worker.py`` directly (see the
    L2.6C qualification report), exactly like ASR/whisper's own
    ``NOT_RUN`` convention before the worker has ever processed a
    Candidate.
    """
    details: dict[str, Any] = {}
    try:
        role = role_for_candidate(
            clip_index=clip.clip_index, retry_action=candidate.retry_action, scene_transition_mode=None,
        )
    except WorkflowSelectionError as exc:
        return QCEvidenceItem(
            check_id="temporal_continuity.boundary", category="TEMPORAL_CONTINUITY",
            provider="qc_temporal_continuity + domain.invariants", provider_version="v1",
            method="DETERMINISTIC", status="ERROR", details={"workflow_role": None},
            error_reason=f"WORKFLOW_ROLE_UNRESOLVED: {exc}",
        )
    details["workflow_role"] = role.value
    details["current_candidate_id"] = str(candidate.id)
    details["current_candidate_fingerprint"] = _candidate_artifact_fingerprint(candidate)

    if clip.clip_index == 1 and clip.previous_canonical_clip_id is None:
        details["temporal_continuity_finding"] = "NOT_APPLICABLE_START"
        details["previous_canonical_candidate_id"] = None
        return QCEvidenceItem(
            check_id="temporal_continuity.boundary", category="TEMPORAL_CONTINUITY",
            provider="qc_temporal_continuity + domain.invariants", provider_version="v1",
            method="DETERMINISTIC", status="NOT_RUN", details=details,
            error_reason="Clip 1 START has no predecessor -- continuity is NOT_APPLICABLE, not evaluated",
        )

    predecessor_candidate: Candidate | None = None
    finding = "PREDECESSOR_LINK_MISSING"
    status: QCEvidenceStatus = "NOT_RUN"
    severity_hint: Literal["INFO", "WARNING", "BLOCKING_CANDIDATE_FOR_REVIEW"] | None = "INFO"

    if clip.previous_canonical_clip_id is not None:
        predecessor_clip = session.get(Clip, clip.previous_canonical_clip_id)
        if predecessor_clip is None:
            finding, status, severity_hint = "PREDECESSOR_CLIP_MISSING", "BLOCKING", "BLOCKING_CANDIDATE_FOR_REVIEW"
        elif predecessor_clip.canonical_candidate_id is None:
            finding, status = "PREDECESSOR_HAS_NO_CANONICAL_CANDIDATE_YET", "WARNING"
        else:
            candidate_row = session.get(Candidate, predecessor_clip.canonical_candidate_id)
            if candidate_row is None:
                finding, status, severity_hint = "PREDECESSOR_CANDIDATE_MISSING", "BLOCKING", "BLOCKING_CANDIDATE_FOR_REVIEW"
            else:
                try:
                    validate_canonical_candidate(predecessor_clip, candidate_row)
                    finding = "PREDECESSOR_CANONICAL_VALID"
                    predecessor_candidate = candidate_row  # ONLY path that binds a continuity source
                except DomainInvariantError:
                    severity_hint = "BLOCKING_CANDIDATE_FOR_REVIEW"
                    status = "BLOCKING"
                    if candidate_row.status.value == "REJECTED":
                        finding = "REJECTED_PREDECESSOR_DETECTED"
                    elif candidate_row.status.value in {"FAILED", "ABORTED"}:
                        finding = "FAILED_PREDECESSOR_DETECTED"
                    else:
                        finding = "PREDECESSOR_INVALID"

    details["temporal_continuity_finding"] = finding
    details["previous_canonical_candidate_id"] = str(predecessor_candidate.id) if predecessor_candidate else None
    details["previous_canonical_fingerprint"] = _candidate_artifact_fingerprint(predecessor_candidate)
    # Explicit, unambiguous safety flags -- never inferred by a caller from
    # the finding string (Section 4).
    details["rejected_candidate_used_as_continuity_source"] = False
    details["failed_candidate_used_as_continuity_source"] = False
    details["dimensional_evidence_status"] = "NOT_RUN"

    if predecessor_candidate is not None and status == "NOT_RUN":
        status = "NOT_RUN"  # bound, but dimensional evidence requires the qualification-only live path
        details["temporal_continuity_finding"] = "PREDECESSOR_BOUND_DIMENSIONAL_EVIDENCE_NOT_RUN"

    return QCEvidenceItem(
        check_id="temporal_continuity.boundary", category="TEMPORAL_CONTINUITY",
        provider="qc_temporal_continuity + domain.invariants", provider_version="v1",
        method="DETERMINISTIC", status=status, severity_hint=severity_hint, details=details,
    )


def bridge_temporal_planning_evidence(session: Session, candidate: Candidate) -> tuple[QCEvidenceItem | None, dict[str, Any]]:
    """Batch K evidence bridge -- strictly read-only over
    ``PipelineRun.planning_evidence_json``. Never writes to it."""
    run = _resolve_pipeline_run(session, candidate.id)
    if run is None or not run.planning_evidence_json:
        return None, {}
    evidence = dict(run.planning_evidence_json or {})
    details = {
        key: evidence.get(key)
        for key in (
            "expected_speech_sec",
            "safe_speech_sec",
            "available_speech_sec",
            "speech_occupancy_ratio",
            "occupancy_below_soft_target",
            "temporal_packing_applied",
            "content_repair_required",
            "speaker_calibration_sample_count",
        )
    }
    item = QCEvidenceItem(
        check_id="dialogue_asr.planning_bridge",
        category="DIALOGUE_ASR",
        provider="production.speech_contract (Batch K planning evidence)",
        provider_version="batch-k-v1",
        method="DETERMINISTIC",
        status="PASS",
        expected_value=details.get("safe_speech_sec"),
        details=details,
    )
    fingerprint = {"pipeline_run_id": str(run.id), "planning_bridge_details": _stable_hash(details)}
    return item, fingerprint


def build_qc_evidence_bundle(
    session: Session,
    candidate_id: Any,
    *,
    force_refresh: bool = False,
    persist: bool = True,
) -> QCEvidenceBundle:
    """Build (or reuse a still-valid cached) ``QCEvidenceBundle`` for one
    Candidate. Pure metadata aggregation -- reads only already-persisted
    rows, launches nothing expensive, and never triggers a fresh
    Whisper/identity/etc. run itself.

    ``persist=False`` (preview mode) performs the identical projection but
    never writes the derived cache snapshot back -- this is the mode all
    real-fixture qualification must use exclusively (never mutate a real
    historical Candidate's ``qc_review_json``).
    """
    candidate = session.get(Candidate, candidate_id)
    if candidate is None:
        raise ValueError(f"QC_EVIDENCE_CANDIDATE_NOT_FOUND: {candidate_id}")
    clip = session.get(Clip, candidate.clip_id)
    if clip is None:
        raise ValueError("QC_EVIDENCE_REQUIRES_CLIP: candidate has no clip")

    job = _resolve_latest_qc_job(session, candidate.id)
    report = _resolve_quality_report(session, candidate.id)

    items: list[QCEvidenceItem] = []
    completeness: dict[str, bool] = {}
    provider_failures: list[dict[str, Any]] = []
    authoritative_sources: dict[str, Any] = {
        "qc_job_id": str(job.id) if job is not None else None,
        "qc_job_input_checksum": job.input_checksum if job is not None else None,
        "candidate_quality_report_hash": report.report_hash if report is not None else None,
    }

    tm_items, tm_identity, tm_present = _technical_media_items(report)
    items.extend(tm_items)
    completeness["TECHNICAL_MEDIA"] = tm_present
    authoritative_sources["technical_media"] = tm_identity

    audio_items, audio_identity, audio_present = _audio_items(report)
    items.extend(audio_items)
    completeness["AUDIO"] = audio_present
    authoritative_sources["audio"] = audio_identity

    asr_items, asr_identity, asr_present = _dialogue_asr_items(session, candidate, job)
    items.extend(asr_items)
    bridge_item, bridge_identity = bridge_temporal_planning_evidence(session, candidate)
    if bridge_item is not None:
        items.append(bridge_item)
        asr_identity = {**asr_identity, **bridge_identity}
    completeness["DIALOGUE_ASR"] = asr_present
    authoritative_sources["dialogue_asr"] = asr_identity

    align_items, align_identity, align_present = _dialogue_alignment_items(candidate, report)
    items.extend(align_items)
    completeness["DIALOGUE_ALIGNMENT"] = align_present
    authoritative_sources["dialogue_alignment"] = align_identity

    events_by_adapter: dict[str, QCJobEvent | None] = {}
    for adapter_id, category in (
        ("face_identity", "FACE_IDENTITY"),
        ("voice_embedding", "VOICE_IDENTITY"),
        ("speaker_diarization", "SPEAKER_IDENTITY"),
        ("lip_sync", "LIP_SYNC"),
        ("visual_continuity", "VISUAL_CONTINUITY"),
        ("vlm_review", "VISUAL_QUALITY"),
    ):
        if job is None:
            items.append(
                QCEvidenceItem(
                    check_id=f"{category.lower()}.{adapter_id}",
                    category=category,
                    provider=adapter_id,
                    method=_METHOD_BY_ADAPTER.get(adapter_id, "MODEL_BASED"),
                    status="NOT_RUN",
                    error_reason="QC worker has not processed this Candidate",
                )
            )
            completeness[category] = False
            events_by_adapter[adapter_id] = None
            continue
        event = _resolve_latest_event(session, job.id, adapter_id)
        events_by_adapter[adapter_id] = event
        if event is None:
            items.append(
                QCEvidenceItem(
                    check_id=f"{category.lower()}.{adapter_id}",
                    category=category,
                    provider=adapter_id,
                    method=_METHOD_BY_ADAPTER.get(adapter_id, "MODEL_BASED"),
                    status="NOT_RUN",
                    qc_job_id=str(job.id),
                    error_reason=f"{adapter_id} adapter was not part of the requested adapter set",
                )
            )
            completeness[category] = False
            continue
        item = _adapter_event_item(event, job, category=category)  # type: ignore[arg-type]
        items.append(item)
        completeness[category] = event.status != "UNAVAILABLE"
        authoritative_sources[category.lower()] = {
            "qc_job_event_id": str(event.id),
            "adapter_version": event.adapter_version,
            "model_artifact_id": str(event.model_artifact_id) if event.model_artifact_id else None,
        }
        if event.error_message:
            provider_failures.append({"category": category, "provider": adapter_id, "error": event.error_message})
        if adapter_id == "vlm_review":
            # Batch L2.6D1 Section 32: rubric version, sampled frame
            # timestamps, role/scene-transition context, and prop
            # expectations all live inside the adapter's own evidence_json
            # payload -- QCJob.input_checksum (candidate-artifact-scoped)
            # does not vary with them, so they must be folded into this
            # category's own fingerprint explicitly or a rubric/role/prop
            # change would silently reuse stale cached semantic evidence.
            vlm_raw_evidence = dict(event.evidence_json or {})
            authoritative_sources["visual_quality"]["rubric_contract_version"] = vlm_raw_evidence.get("rubric_contract_version")
            authoritative_sources["visual_quality"]["workflow_role"] = vlm_raw_evidence.get("workflow_role")
            authoritative_sources["visual_quality"]["scene_transition_mode"] = vlm_raw_evidence.get("scene_transition_mode")
            authoritative_sources["visual_quality"]["frame_timestamps"] = vlm_raw_evidence.get("frame_timestamps")
            authoritative_sources["visual_quality"]["prop_expectation_names"] = tuple(
                str(p.get("name")) for p in (vlm_raw_evidence.get("prop_expectations") or []) if isinstance(p, dict) and p.get("name")
            )

    lineage_item = evaluate_production_lineage_evidence(session, candidate, clip)
    items.append(lineage_item)
    completeness["PRODUCTION_LINEAGE"] = lineage_item.status not in {"ERROR", "UNAVAILABLE"}
    authoritative_sources["production_lineage"] = _stable_hash(lineage_item.details)

    temporal_continuity_item = evaluate_temporal_continuity_evidence(session, candidate, clip)
    items.append(temporal_continuity_item)
    completeness["TEMPORAL_CONTINUITY"] = temporal_continuity_item.status not in {"ERROR", "UNAVAILABLE"}
    # Section 32: fingerprint composed from BOTH artifact identities (plus
    # role/finding) so a change to either the previous canonical or the
    # current Candidate invalidates the cached bundle -- never an
    # ambiguous "latest predecessor" identity.
    authoritative_sources["temporal_continuity"] = _stable_hash({
        "workflow_role": temporal_continuity_item.details.get("workflow_role"),
        "finding": temporal_continuity_item.details.get("temporal_continuity_finding"),
        "previous_canonical_fingerprint": temporal_continuity_item.details.get("previous_canonical_fingerprint"),
        "current_candidate_fingerprint": temporal_continuity_item.details.get("current_candidate_fingerprint"),
    })

    # ------------------------------------------------------------------
    # Batch L2: structured semantic evidence, PROJECTED from the same
    # events fetched above -- never a new inference run, never a second
    # evidence-writing authority. See qc_semantic_evidence.py.
    # ------------------------------------------------------------------
    face_event = events_by_adapter.get("face_identity")
    voice_event = events_by_adapter.get("voice_embedding")
    diarization_event = events_by_adapter.get("speaker_diarization")
    lip_sync_event = events_by_adapter.get("lip_sync")
    vlm_event = events_by_adapter.get("vlm_review")
    whisper_event = _resolve_latest_event(session, job.id, "whisper_timeline") if job is not None else None

    diarization_evidence = build_diarization_evidence(diarization_event)
    items.append(
        QCEvidenceItem(
            check_id="speaker_identity.diarization_structured",
            category="SPEAKER_IDENTITY",
            provider="speaker_diarization",
            method="DETERMINISTIC",
            status=diarization_evidence.status,
            details=diarization_evidence.model_dump(mode="json"),
            error_reason=diarization_evidence.reason,
        )
    )

    expected_characters = resolve_expected_character_identities(candidate)
    visual_identity_observations = []
    voice_identity_observations = []
    if expected_characters:
        for identity, binding in expected_characters:
            reference_paths = tuple(str(index) for index in binding.picture_slot_indexes)
            visual_obs = build_visual_identity_observation(
                event=face_event, character_identity=identity, reference_paths=reference_paths
            )
            visual_identity_observations.append(visual_obs)
            items.append(
                QCEvidenceItem(
                    check_id=f"face_identity.visual_identity.{identity}",
                    category="FACE_IDENTITY",
                    provider="face_identity",
                    method="MODEL_BASED",
                    status=visual_obs.status,
                    normalized_score=visual_obs.representative_score,
                    details=visual_obs.model_dump(mode="json"),
                    error_reason=visual_obs.reason,
                )
            )
            voice_obs = build_voice_identity_observation(
                event=voice_event, character_identity=identity, reference_paths=(str(binding.audio_slot_index),)
            )
            voice_identity_observations.append(voice_obs)
            items.append(
                QCEvidenceItem(
                    check_id=f"voice_identity.voice_identity.{identity}",
                    category="VOICE_IDENTITY",
                    provider="voice_embedding",
                    method="MODEL_BASED",
                    status=voice_obs.status,
                    normalized_score=voice_obs.representative_score,
                    details=voice_obs.model_dump(mode="json"),
                    error_reason=voice_obs.reason,
                )
            )
    else:
        # No bindings snapshot on this ClipSpec -- report honestly rather
        # than silently skipping character-level identity evidence.
        visual_identity_observations.append(
            build_visual_identity_observation(event=face_event, character_identity="UNKNOWN", reference_paths=())
        )

    expected_speaker_key = None
    dialogue_turns = (candidate.clip_spec_json or {}).get("dialogue_turns") or []
    if dialogue_turns and isinstance(dialogue_turns[-1], dict):
        expected_speaker_key = dialogue_turns[-1].get("speaker_key")
    speaker_mouth = build_speaker_mouth_evidence(
        lip_sync_event=lip_sync_event,
        diarization=diarization_evidence,
        expected_speaker_key=expected_speaker_key,
        expected_character_identity=None,
    )
    items.append(
        QCEvidenceItem(
            check_id="speaker_mouth.fusion",
            category="SPEAKER_MOUTH",
            provider="lip_sync+speaker_diarization+whisper_timeline",
            method="MODEL_BASED",
            status=speaker_mouth.status,
            details=speaker_mouth.model_dump(mode="json"),
            error_reason=speaker_mouth.reason,
        )
    )
    completeness["SPEAKER_MOUTH"] = speaker_mouth.status not in {"NOT_RUN", "UNAVAILABLE"}

    visual_quality = build_visual_quality_evidence(vlm_event)
    # Batch L2.6D1-D: gate on capability_status, NEVER on parse_status
    # alone -- a structurally valid JSON parse from an ungrounded/
    # deferred provider must never read as usable ("WARNING", i.e.
    # advisory-but-available) evidence. "PROVIDER_DEFERRED" is a system
    # capability fact (semantic visual QC is not yet qualified for
    # production), not a Candidate quality failure -- it maps to
    # "NOT_RUN", the same honest status used elsewhere in this module
    # for "the worker hasn't produced this evidence yet".
    _VISUAL_QUALITY_STATUS_BY_CAPABILITY: dict[str, QCEvidenceStatus] = {
        "AVAILABLE": "WARNING",
        "PROVIDER_DEFERRED": "NOT_RUN",
        "PROVIDER_ERROR": "UNAVAILABLE",
        "INSUFFICIENT_EVIDENCE": "INSUFFICIENT_EVIDENCE",
        "NOT_APPLICABLE": "NOT_RUN",
    }
    items.append(
        QCEvidenceItem(
            check_id="visual_quality.vlm_structured",
            category="VISUAL_QUALITY",
            provider="vlm_review",
            method="MODEL_BASED",
            status=_VISUAL_QUALITY_STATUS_BY_CAPABILITY[visual_quality.capability_status],
            details=visual_quality.model_dump(mode="json"),
            error_reason=visual_quality.reason
            or ("semantic visual QC is deferred pending a qualified grounded VLM provider" if visual_quality.capability_status == "PROVIDER_DEFERRED" else None),
        )
    )
    completeness["VISUAL_QUALITY"] = visual_quality.capability_status == "AVAILABLE"

    # NARRATIVE: no durable adapter/QCJob produces this yet -- honestly
    # NOT_RUN in the normal projection path. Real invocation (reusing the
    # existing local LLM, never a new model) is qualification-only, per
    # resource-safety scope (see qc_semantic_evidence.py's
    # build_narrative_evidence_request_messages/parse_narrative_evidence_response).
    items.append(
        QCEvidenceItem(
            check_id="narrative.structured_evidence",
            category="NARRATIVE",
            provider="qc_semantic_evidence.narrative",
            method="MODEL_BASED",
            status="NOT_RUN",
            error_reason="narrative evidence is qualification-only in Batch L2; not run in the normal projection path",
        )
    )
    completeness["NARRATIVE"] = False

    # Role-aware continuity (Sections 21-24) -- an additional, role-labeled
    # item alongside the raw VISUAL_CONTINUITY adapter projection above.
    workflow_role_for_continuity = None
    try:
        workflow_role_for_continuity = role_for_candidate(
            clip_index=clip.clip_index, retry_action=candidate.retry_action, scene_transition_mode=None
        )
    except WorkflowSelectionError:
        workflow_role_for_continuity = None
    scene_transition_mode = resolve_scene_transition_mode(candidate)
    visual_continuity_component = dict((report.components_json or {}).get("visual_continuity") or {}) if report is not None else {}
    visual_continuity_event = events_by_adapter.get("visual_continuity")
    raft_metrics = dict(visual_continuity_event.metrics_json or {}) if visual_continuity_event is not None else None
    continuity_role_evidence = build_continuity_role_evidence(
        workflow_role=workflow_role_for_continuity,
        scene_transition_mode=scene_transition_mode,
        technical_status=_STATUS_FROM_ADAPTER_STATUS.get(str(visual_continuity_component.get("status")), "NOT_RUN"),
        technical_details=visual_continuity_component,
        raft_metrics=raft_metrics,
    )
    items.append(
        QCEvidenceItem(
            check_id="visual_continuity.role_aware",
            category="VISUAL_CONTINUITY",
            provider="qc_semantic_evidence.continuity_role",
            method="DETERMINISTIC",
            status=continuity_role_evidence.technical_continuity_status,
            details=continuity_role_evidence.model_dump(mode="json"),
        )
    )

    conflicts: list[EvidenceConflict] = []
    if visual_identity_observations:
        conflict = detect_identity_vlm_conflict(
            visual_identity=visual_identity_observations[0], visual_quality=visual_quality
        )
        if conflict is not None:
            conflicts.append(conflict)
        mouth_conflict = detect_lipsync_facetrack_conflict(
            speaker_mouth=speaker_mouth, visual_identity=visual_identity_observations[0]
        )
        if mouth_conflict is not None:
            conflicts.append(mouth_conflict)

    actual_ending_evidence = build_actual_ending_evidence(
        whisper_event=whisper_event, diarization=diarization_evidence
    )

    if any(item.status == "ERROR" for item in items) and not all(item.status == "ERROR" for item in items):
        run_status: Literal["COMPLETE", "PARTIAL", "FAILED"] = "PARTIAL"
    elif all(item.status in {"ERROR", "UNAVAILABLE", "NOT_RUN"} for item in items):
        run_status = "FAILED"
    elif provider_failures:
        run_status = "PARTIAL"
    else:
        run_status = "COMPLETE"

    bundle_fingerprint = _stable_hash({"sources": authoritative_sources, "version": QC_EVIDENCE_CONTRACT_VERSION})

    evidence_provenance = {item.check_id: item.provider for item in items}

    bundle = QCEvidenceBundle(
        candidate_id=str(candidate.id),
        clip_id=str(clip.id),
        generated_at=datetime.now(UTC).isoformat(),
        run_status=run_status,
        evidence_completeness=completeness,
        provider_failures=tuple(provider_failures),
        items=tuple(items),
        evidence_provenance=evidence_provenance,
        authoritative_sources=authoritative_sources,
        bundle_fingerprint=bundle_fingerprint,
        conflicts=tuple(conflicts),
        actual_ending_evidence=actual_ending_evidence,
    )

    if not force_refresh:
        cached = _try_reuse_cached_bundle(candidate, bundle_fingerprint)
        if cached is not None:
            return cached

    if persist:
        candidate.qc_review_json = {
            **dict(candidate.qc_review_json or {}),
            "qc_evidence_bundle": bundle.model_dump(mode="json"),
        }

    return bundle


def _try_reuse_cached_bundle(candidate: Candidate, current_fingerprint: str) -> QCEvidenceBundle | None:
    """Round-2 amendment #3: the cache is never required for correctness.

    Reuse only when the cached snapshot's contract version matches AND its
    ``bundle_fingerprint`` (derived from the exact same authoritative
    identities) matches the freshly computed one. Missing, malformed, or
    stale-fingerprint cache -> return ``None`` so the caller's freshly-built
    bundle (already computed above) is used instead. A malformed cache is
    safely ignored, never allowed to corrupt Candidate state.
    """
    raw = (candidate.qc_review_json or {}).get("qc_evidence_bundle")
    if not isinstance(raw, dict):
        return None
    try:
        cached = QCEvidenceBundle.model_validate(raw)
    except ValidationError:
        return None
    if cached.contract_version != QC_EVIDENCE_CONTRACT_VERSION:
        return None
    if cached.bundle_fingerprint != current_fingerprint:
        return None
    return cached
