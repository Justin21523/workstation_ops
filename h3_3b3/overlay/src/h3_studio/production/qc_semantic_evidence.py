"""Batch L2 -- Semantic & Multimodal QC Evidence.

Structured evidence built by PROJECTING the existing real QC provider
outputs (InsightFace face_identity, SpeechBrain voice_embedding, pyannote
speaker_diarization, SyncNet lip_sync, RAFT visual_continuity, Qwen-VL
vlm_review -- all already durable in ``QCJobEvent`` per
``production/qc_evidence.py``'s QC AUTHORITY MAP). This module never runs
new inference in-process, never invents a capability that does not exist,
and never resolves a cross-provider conflict -- it only makes evidence
honest, structured, and comparable.

**Binding scope discipline** (Batch L2, sections 27/31/41): every function
here produces EVIDENCE ONLY.
  - No overall quality score.
  - No Candidate PASS/FAIL/AUTO_* decision of any kind.
  - No mutation of Beat completion, Story Memory, or ``Clip
    .actual_ending_state_json`` (``ActualEndingEvidence`` is a separate,
    unpersisted observation -- see its docstring).
  - No universal accept/reject threshold. Any threshold appearing below
    (e.g. InsightFace's PASS/FAIL split, SpeechBrain's PASS/REVIEW_REQUIRED
    split) is the *provider adapter's own* raw-output interpretation
    (`qc/inference_runner.py`), reused verbatim here to classify MISMATCH
    vs INSUFFICIENT_EVIDENCE -- never a new production-acceptance policy.

**Identity is Subject <-> Character <-> reference slot, never screen
position** (Batch L2 sections 9/11; ``production/speaker_binding.py``'s own
docstring makes the same point). Every identity/voice item below is labeled
by ``SpeakerBinding.character_label``/``canonical_character_identity``, not
by "left"/"right" or a raw track index.
"""

from __future__ import annotations

import itertools
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from h3_studio.db.models import Candidate, QCJobEvent
from h3_studio.domain.enums import SceneTransitionMode, WorkflowRole
from h3_studio.production.speaker_binding import SpeakerBinding, canonical_character_identity

QC_SEMANTIC_EVIDENCE_CONTRACT_VERSION = 1

EvidenceStatus = Literal[
    "PASS", "WARNING", "BLOCKING", "UNAVAILABLE", "NOT_RUN", "ERROR", "INSUFFICIENT_EVIDENCE"
]


# ---------------------------------------------------------------------------
# Visual identity (Sections 9-11)
# ---------------------------------------------------------------------------


class VisualIdentityObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    character_identity: str
    reference_source: tuple[str, ...]
    sampled_frames: int
    face_frames: int
    coverage_ratio: float | None
    similarity_min: float | None
    similarity_median: float | None
    similarity_max: float | None
    representative_score: float | None
    status: EvidenceStatus
    reason: str | None = None


def _percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        raise ValueError("empty distribution")
    index = min(len(sorted_values) - 1, max(0, round(fraction * (len(sorted_values) - 1))))
    return sorted_values[index]


def build_visual_identity_observation(
    *,
    event: QCJobEvent | None,
    character_identity: str,
    reference_paths: tuple[str, ...],
) -> VisualIdentityObservation:
    """Project one ``face_identity`` ``QCJobEvent`` into a coverage-aware
    observation for ``character_identity``.

    Distinguishes MISMATCH (faces were found and scored, similarity is low)
    from NOT_OBSERVABLE (no usable face frames at all -- occlusion, back
    turned, offscreen, motion blur, too small) per Section 10. The
    adapter's own PASS/FAIL threshold (55.0, ``qc/inference_runner.py``) is
    reused verbatim to classify the score, never re-derived here.
    """
    if event is None:
        return VisualIdentityObservation(
            character_identity=character_identity,
            reference_source=reference_paths,
            sampled_frames=0,
            face_frames=0,
            coverage_ratio=None,
            similarity_min=None,
            similarity_median=None,
            similarity_max=None,
            representative_score=None,
            status="NOT_RUN",
            reason="face_identity adapter has not been run for this Candidate",
        )
    metrics = dict(event.metrics_json or {})
    evidence = dict(event.evidence_json or {})
    sampled = int(metrics.get("sampled_frames") or 0)
    face_frames = int(metrics.get("face_frames") or 0)
    coverage = (face_frames / sampled) if sampled > 0 else None
    similarities = [float(v) for v in evidence.get("similarities") or [] if isinstance(v, int | float)]

    if event.status == "UNAVAILABLE":
        return VisualIdentityObservation(
            character_identity=character_identity,
            reference_source=reference_paths,
            sampled_frames=sampled,
            face_frames=face_frames,
            coverage_ratio=coverage,
            similarity_min=None,
            similarity_median=None,
            similarity_max=None,
            representative_score=None,
            status="UNAVAILABLE",
            reason=event.error_message,
        )
    if not similarities or face_frames == 0:
        # Real faces were never found in the sampled frames -- this is
        # NOT_OBSERVABLE (occlusion/offscreen/etc.), not a mismatch.
        return VisualIdentityObservation(
            character_identity=character_identity,
            reference_source=reference_paths,
            sampled_frames=sampled,
            face_frames=face_frames,
            coverage_ratio=coverage,
            similarity_min=None,
            similarity_median=None,
            similarity_max=None,
            representative_score=None,
            status="INSUFFICIENT_EVIDENCE",
            reason="no face detected in sampled frames -- identity not observable, not a mismatch",
        )
    ordered = sorted(similarities)
    raw_mean_similarity = metrics.get("mean_similarity")
    mean_similarity = float(raw_mean_similarity) if raw_mean_similarity is not None else None
    representative = mean_similarity if mean_similarity is not None else sum(ordered) / len(ordered)
    # Low coverage must not read the same as high coverage with an
    # identical score (Section 30) -- flag thin coverage explicitly rather
    # than silently reporting a confident-looking PASS/FAIL.
    if coverage is not None and coverage < 0.25:
        status: EvidenceStatus = "INSUFFICIENT_EVIDENCE"
        reason = f"only {face_frames}/{sampled} sampled frames had a usable face (low coverage)"
    else:
        status = "PASS" if representative >= 0.55 else "BLOCKING"
        reason = None
    return VisualIdentityObservation(
        character_identity=character_identity,
        reference_source=reference_paths,
        sampled_frames=sampled,
        face_frames=face_frames,
        coverage_ratio=coverage,
        similarity_min=ordered[0],
        similarity_median=_percentile(ordered, 0.5),
        similarity_max=ordered[-1],
        representative_score=representative,
        status=status,
        reason=reason,
    )


def resolve_expected_characters(candidate: Candidate) -> tuple[SpeakerBinding, ...]:
    """Read the ClipSpec's own bindings snapshot -- the same Subject <->
    Character <-> reference-slot authority ``speaker_binding.py`` defines.
    Never inferred from screen position."""
    raw_bindings = (candidate.clip_spec_json or {}).get("bindings") or []
    bindings: list[SpeakerBinding] = []
    for item in raw_bindings:
        if isinstance(item, dict):
            try:
                bindings.append(SpeakerBinding.model_validate(item))
            except (TypeError, ValueError):
                continue
    return tuple(bindings)


def resolve_expected_character_identities(candidate: Candidate) -> tuple[tuple[str, SpeakerBinding], ...]:
    """Same as ``resolve_expected_characters`` but paired with each
    binding's canonical identity string (``entity_key`` or
    ``character_label`` or ``speaker_key``, in that precedence order --
    see ``speaker_binding.canonical_character_identity``)."""
    return tuple((canonical_character_identity(binding), binding) for binding in resolve_expected_characters(candidate))


# ---------------------------------------------------------------------------
# Voice identity (Sections 12-13)
# ---------------------------------------------------------------------------


class VoiceIdentityObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    character_identity: str
    reference_source: tuple[str, ...]
    reference_count: int
    similarity_min: float | None
    similarity_median: float | None
    similarity_max: float | None
    representative_score: float | None
    status: EvidenceStatus
    reason: str | None = None


# Adapter-level minimum sample count below which SpeechBrain's own cosine
# similarity is known to be unreliable (very short utterances). This is a
# technical/calibration threshold for INTERPRETING the raw adapter output,
# not a production acceptance policy (Section 31).
_MIN_RELIABLE_REFERENCE_COUNT = 1


def build_voice_identity_observation(
    *, event: QCJobEvent | None, character_identity: str, reference_paths: tuple[str, ...]
) -> VoiceIdentityObservation:
    if event is None:
        return VoiceIdentityObservation(
            character_identity=character_identity,
            reference_source=reference_paths,
            reference_count=0,
            similarity_min=None,
            similarity_median=None,
            similarity_max=None,
            representative_score=None,
            status="NOT_RUN",
            reason="voice_embedding adapter has not been run for this Candidate",
        )
    metrics = dict(event.metrics_json or {})
    evidence = dict(event.evidence_json or {})
    reference_count = int(metrics.get("reference_count") or 0)
    similarities = [float(v) for v in evidence.get("similarities") or [] if isinstance(v, int | float)]

    if event.status == "UNAVAILABLE":
        return VoiceIdentityObservation(
            character_identity=character_identity,
            reference_source=reference_paths,
            reference_count=reference_count,
            similarity_min=None,
            similarity_median=None,
            similarity_max=None,
            representative_score=None,
            status="UNAVAILABLE",
            reason=event.error_message,
        )
    if not similarities:
        return VoiceIdentityObservation(
            character_identity=character_identity,
            reference_source=reference_paths,
            reference_count=reference_count,
            similarity_min=None,
            similarity_median=None,
            similarity_max=None,
            representative_score=None,
            status="INSUFFICIENT_EVIDENCE",
            reason="no usable reference-comparison audio -- speech may be silence or too short",
        )
    ordered = sorted(similarities)
    raw_mean_cosine = metrics.get("mean_cosine")
    mean_cosine = float(raw_mean_cosine) if raw_mean_cosine is not None else None
    representative = mean_cosine if mean_cosine is not None else sum(ordered) / len(ordered)
    if reference_count < _MIN_RELIABLE_REFERENCE_COUNT:
        status: EvidenceStatus = "INSUFFICIENT_EVIDENCE"
        reason = "insufficient reference-comparison sample to reliably embed"
    else:
        status = "PASS" if representative >= 0.65 else "WARNING"
        reason = None
    return VoiceIdentityObservation(
        character_identity=character_identity,
        reference_source=reference_paths,
        reference_count=reference_count,
        similarity_min=ordered[0],
        similarity_median=_percentile(ordered, 0.5),
        similarity_max=ordered[-1],
        representative_score=representative,
        status=status,
        reason=reason,
    )


# ---------------------------------------------------------------------------
# Diarization (Section 14)
# ---------------------------------------------------------------------------


class DiarizationEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_count: int
    speaker_cluster_count: int
    turns: tuple[dict[str, Any], ...]
    overlap_detected: bool | None
    status: EvidenceStatus
    reason: str | None = None
    # Explicit reminder that these are anonymous clusters, not Subject IDs
    # (Section 14) -- identity assignment belongs to voice/reference
    # evidence, never to a diarization label directly.
    clusters_are_anonymous_not_subject_identities: bool = True


def build_diarization_evidence(event: QCJobEvent | None) -> DiarizationEvidence:
    if event is None:
        return DiarizationEvidence(
            turn_count=0,
            speaker_cluster_count=0,
            turns=(),
            overlap_detected=None,
            status="NOT_RUN",
            reason="speaker_diarization adapter has not been run for this Candidate",
        )
    if event.status == "UNAVAILABLE":
        return DiarizationEvidence(
            turn_count=0,
            speaker_cluster_count=0,
            turns=(),
            overlap_detected=None,
            status="UNAVAILABLE",
            reason=event.error_message,
        )
    evidence = dict(event.evidence_json or {})
    metrics = dict(event.metrics_json or {})
    turns = tuple(item for item in evidence.get("turns") or [] if isinstance(item, dict))
    overlap_detected: bool | None = None
    sorted_turns = sorted(turns, key=lambda item: float(item.get("start", 0.0)))
    for previous, current in itertools.pairwise(sorted_turns):
        if float(current.get("start", 0.0)) < float(previous.get("end", 0.0)):
            overlap_detected = True
            break
    else:
        if sorted_turns:
            overlap_detected = False
    return DiarizationEvidence(
        turn_count=int(metrics.get("turn_count") or len(turns)),
        speaker_cluster_count=int(metrics.get("speaker_count") or len({t.get("speaker") for t in turns})),
        turns=turns,
        overlap_detected=overlap_detected,
        status="PASS" if turns else "INSUFFICIENT_EVIDENCE",
        reason=None if turns else "no speaker turns recognized",
    )


# ---------------------------------------------------------------------------
# Speaker <-> mouth evidence (Sections 15-17)
# ---------------------------------------------------------------------------


class SpeakerMouthObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    expected_speaker_key: str | None
    expected_character_identity: str | None
    lip_sync_track_count: int | None
    lip_sync_best_min_distance: float | None
    lip_sync_calibration_status: str
    diarization_turn_count: int
    status: EvidenceStatus
    reason: str


def build_speaker_mouth_evidence(
    *,
    lip_sync_event: QCJobEvent | None,
    diarization: DiarizationEvidence,
    expected_speaker_key: str | None,
    expected_character_identity: str | None,
) -> SpeakerMouthObservation:
    """Honest, conservative speaker<->mouth fusion evidence (Sections 15-17).

    The current SyncNet adapter (``qc/inference_runner.py::_run_lip_sync``)
    returns only a single-track best-distance AV-offset score with no
    per-character face-track attribution and explicitly states its own
    output "requires project calibration" before any PASS threshold exists
    (``status="REVIEW_REQUIRED"`` unconditionally, no ``score``). There is
    today no capability that maps a specific tracked face to "the mouth
    that produced this speech segment" among multiple visible characters.

    Per Section 16 this function must never fabricate a PASS/mismatch
    verdict it cannot support -- it reports ``INSUFFICIENT_EVIDENCE``
    whenever the fusion cannot be computed, which is the honest outcome for
    almost every real Candidate today, and says exactly why.
    """
    if lip_sync_event is None:
        return SpeakerMouthObservation(
            expected_speaker_key=expected_speaker_key,
            expected_character_identity=expected_character_identity,
            lip_sync_track_count=None,
            lip_sync_best_min_distance=None,
            lip_sync_calibration_status="NOT_RUN",
            diarization_turn_count=diarization.turn_count,
            status="NOT_RUN",
            reason="lip_sync adapter has not been run for this Candidate",
        )
    if lip_sync_event.status == "UNAVAILABLE":
        return SpeakerMouthObservation(
            expected_speaker_key=expected_speaker_key,
            expected_character_identity=expected_character_identity,
            lip_sync_track_count=None,
            lip_sync_best_min_distance=None,
            lip_sync_calibration_status="UNAVAILABLE",
            diarization_turn_count=diarization.turn_count,
            status="UNAVAILABLE",
            reason=lip_sync_event.error_message or "lip_sync adapter unavailable",
        )
    metrics = dict(lip_sync_event.metrics_json or {})
    track_count = metrics.get("track_count")
    best_min_distance = metrics.get("best_min_distance")
    return SpeakerMouthObservation(
        expected_speaker_key=expected_speaker_key,
        expected_character_identity=expected_character_identity,
        lip_sync_track_count=int(track_count) if track_count is not None else None,
        lip_sync_best_min_distance=float(best_min_distance) if best_min_distance is not None else None,
        lip_sync_calibration_status="REQUIRES_PROJECT_CALIBRATION",
        diarization_turn_count=diarization.turn_count,
        status="INSUFFICIENT_EVIDENCE",
        reason=(
            "SyncNet raw AV-offset evidence has no per-character face-track "
            "attribution and is uncalibrated (REVIEW_REQUIRED by design); "
            "cannot yet confirm which visible mouth produced the expected "
            "speaker's speech -- reporting raw evidence only, no verdict"
        ),
    )


# ---------------------------------------------------------------------------
# Role-aware continuity (Sections 21-24)
# ---------------------------------------------------------------------------


class ContinuityRoleEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    workflow_role: str | None
    scene_transition_mode: str | None
    requires_strong_visual_continuity: bool
    technical_continuity_status: EvidenceStatus
    technical_continuity_details: dict[str, Any]
    raft_diagnostic_only: bool = True
    raft_metrics: dict[str, Any] | None = None
    note: str


def resolve_scene_transition_mode(candidate: Candidate) -> SceneTransitionMode | None:
    """Same multi-source fallback pattern already established at
    ``production/candidate_retry.py::_scene_transition_mode_from_parent``
    -- reused here read-only for post-hoc evidence, not re-derived."""
    qc_review = dict(candidate.qc_review_json or {})
    metadata = dict((candidate.workflow_snapshot_json or {}).get("metadata") or {})
    temporal = dict(metadata.get("temporal_contract") or {})
    contract_snapshot = dict(candidate.production_contract_snapshot_json or {}) if hasattr(candidate, "production_contract_snapshot_json") else {}
    story_authority = dict(contract_snapshot.get("story_authority") or {}) if isinstance(contract_snapshot, dict) else {}
    raw = (
        qc_review.get("scene_transition_authority")
        or temporal.get("scene_transition_authority")
        or metadata.get("scene_transition_mode")
        or story_authority.get("scene_transition_authority")
        or story_authority.get("scene_transition_mode")
    )
    if not raw:
        return None
    try:
        return SceneTransitionMode(str(raw))
    except ValueError:
        return None


def build_continuity_role_evidence(
    *,
    workflow_role: WorkflowRole | None,
    scene_transition_mode: SceneTransitionMode | None,
    technical_status: EvidenceStatus,
    technical_details: dict[str, Any],
    raft_metrics: dict[str, Any] | None,
) -> ContinuityRoleEvidence:
    """Role-aware continuity interpretation (Sections 21-23).

    CONTINUE expects strong continuity; Clip-1 START has no predecessor
    continuity requirement at all; NEW_SCENE_REESTABLISH must NOT require
    the same camera/location/spatial geometry as the prior scene -- an
    intentional background change is not evidence of a defect. RAFT stays
    diagnostic-only in every role (Section 23) -- camera motion legitimately
    produces large flow and must never be promoted to a critical signal by
    itself.
    """
    if workflow_role is WorkflowRole.START and scene_transition_mode is None:
        requires_strong = False
        note = "Clip 1 START has no predecessor continuity requirement"
        effective_status: EvidenceStatus = "NOT_RUN" if technical_status == "NOT_RUN" else "PASS"
    elif scene_transition_mode is SceneTransitionMode.NEW_SCENE_REESTABLISH:
        requires_strong = False
        note = (
            "NEW_SCENE_REESTABLISH: same camera/location/spatial geometry is "
            "NOT required; only story/character continuity and appropriate "
            "new-scene establishment are evaluated -- an intentional "
            "background change is not evidence of a defect"
        )
        effective_status = "NOT_RUN" if technical_status == "NOT_RUN" else technical_status
    else:
        requires_strong = True
        note = "CONTINUE (or unresolved transition): strong visual continuity is expected"
        effective_status = technical_status

    return ContinuityRoleEvidence(
        workflow_role=workflow_role.value if workflow_role is not None else None,
        scene_transition_mode=scene_transition_mode.value if scene_transition_mode is not None else None,
        requires_strong_visual_continuity=requires_strong,
        technical_continuity_status=effective_status,
        technical_continuity_details=technical_details,
        raft_metrics=raft_metrics,
        note=note,
    )


# ---------------------------------------------------------------------------
# Structured VLM visual-quality evidence (Sections 18-20)
# ---------------------------------------------------------------------------

# Batch L2.6D1-D -- SEMANTIC VISUAL QC REQUALIFICATION CONTRACT.
#
# This is the ONE module-level switch a future batch flips to reactivate
# semantic visual QC in production. It must remain "DEFERRED_UNQUALIFIED"
# until a candidate VLM (a future Qwen multimodal/VL release, InternVL,
# or another model -- never assumed in advance; recorded as
# "TBD -- QUALIFIED MULTIMODAL MODEL" until one actually passes) has
# been proven, via a live qualification batch, to satisfy ALL of:
#
#   1. MODEL / PROJECTOR / RUNTIME compatibility verified (real GGUF/
#      mmproj metadata audit + installed-handler/native-dispatch
#      evidence, not naming assumptions)
#   2. simple visual-contrast grounding PASS (independently-verified
#      synthetic controls, e.g. solid-color-field + geometric-shape
#      fixtures)
#   3. image-swap grounding PASS (same prompt, different images ->
#      correspondingly different, correct answers)
#   4. prompt-variation grounding PASS (same image, different factual
#      questions -> consistent, correct answers)
#   5. real-image sanity PASS (obvious properties on real production
#      frames -- never character-name identification; InsightFace
#      remains identity authority)
#   6. clean-vs-corrupt separation PASS (a genuinely clean frame and a
#      genuinely corrupted frame must be told apart)
#   7. prop PRESENT/ABSENT/NOT_VISIBLE qualification PASS (including at
#      least one real PRESENT-prop media control -- see L2.6D1's
#      documented gap)
#   8. resource lifecycle PASS (no OOM/crash/orphan across a live soak,
#      external ComfyUI preserved)
#   9. full D1 semantic qualification PASS (role-awareness, camera/
#      framing evidence, hallucination-resistance, conflict preservation
#      with deterministic continuity/identity evidence)
#
# See acceptance_runs/phase_l2_6d1_vlm_*, phase_l2_6d1_r1_vlm_grounding_*,
# and phase_l2_6d1_r2_vlm_compare_* for the qualification evidence that
# led to the CURRENT "DEFERRED_UNQUALIFIED" state (the configured
# Qwen3.6-35B-A3B + mmproj pairing was proven NOT visually grounded via
# rigorous, independently-verified controls; the installed llama.cpp/
# libmtmd runtime itself was separately proven NOT broadly broken, since
# an existing on-disk InternVL3.5-14B + its own mmproj DID ground
# correctly on the same controls -- but no production switch was made,
# pending an explicit, separate integration approval).
#
# Future dual-GPU note (architecture-level only, no GPU IDs hardcoded
# here): a future dedicated generation-GPU + dedicated LLM/VLM-GPU
# topology may relax today's CPU-only/single-GPU resource constraints
# that made repeated full-size VLM qualification cycles slow -- the
# Resource Manager must discover actual hardware/runtime topology at
# that time, never assume it in this contract.
SemanticVisualQCStatus = Literal["DEFERRED_UNQUALIFIED", "QUALIFIED"]
SEMANTIC_VISUAL_QC_STATUS: SemanticVisualQCStatus = "DEFERRED_UNQUALIFIED"


def _capability_status_for(
    *, event_status: str | None, parse_status: str, grounding_state: str,
) -> Literal["AVAILABLE", "PROVIDER_DEFERRED", "PROVIDER_ERROR", "INSUFFICIENT_EVIDENCE", "NOT_APPLICABLE"]:
    """Batch L2.6D1-D Section 13 -- the downstream capability contract.
    Distinguishes "evidence available and reliable" from "provider
    deferred" from "provider failed" from "insufficient evidence" so a
    future consumer (Batch M) never has to guess which one it is looking
    at. While ``SEMANTIC_VISUAL_QC_STATUS`` is "DEFERRED_UNQUALIFIED",
    EVERY result -- regardless of its own parse/grounding outcome -- is
    ``PROVIDER_DEFERRED``: a system-level capability fact, not a
    per-Candidate quality judgment (Section 4:
    ``NO_QUALIFIED_VLM_IS_CANDIDATE_FAILURE = FALSE``)."""
    # A genuine execution failure is reported as such regardless of the
    # system-wide deferral switch -- "provider deferred" (a capability
    # fact) and "provider error" (an execution fact) must never collapse
    # into one state (Section 13).
    if event_status == "UNAVAILABLE":
        return "PROVIDER_ERROR"
    if event_status is None or SEMANTIC_VISUAL_QC_STATUS != "QUALIFIED":
        return "PROVIDER_DEFERRED"
    if parse_status == "STRUCTURED" and grounding_state == "GROUNDED":
        return "AVAILABLE"
    return "INSUFFICIENT_EVIDENCE"


class VisualQualityEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    parse_status: Literal["STRUCTURED", "UNSTRUCTURED_FALLBACK", "UNAVAILABLE"]
    observed_characters: tuple[str, ...] = ()
    identity_consistency_observations: tuple[str, ...] = ()
    major_artifact_observations: tuple[str, ...] = ()
    camera_observations: tuple[str, ...] = ()
    action_observations: tuple[str, ...] = ()
    important_prop_observations: tuple[str, ...] = ()
    continuity_observations: tuple[str, ...] = ()
    narrative_observations: tuple[str, ...] = ()
    uncertainty: str | None = None
    raw_response_available: bool = False
    reason: str | None = None
    # Batch L2.6D1 Section 31: versioning/provenance so a future Batch M
    # knows exactly which semantic-evidence contract/inputs it consumes.
    # Additive-only (all optional, default-safe) -- never populated by
    # the pre-D1 single-frame call shape, so existing callers/tests are
    # unaffected.
    adapter_version: str | None = None
    rubric_contract_version: str | None = None
    sampled_frame_timestamps: tuple[float | None, ...] = ()
    boundary_previous_frame_timestamps: tuple[float | None, ...] = ()
    workflow_role: str | None = None
    scene_transition_mode: str | None = None
    prop_expectation_names: tuple[str, ...] = ()
    # Batch L2.6D1-R1 Section 15-16: a valid parsed JSON response is NOT
    # proof of vision -- live qualification (see
    # acceptance_runs/phase_l2_6d1_r1_vlm_grounding_*) proved the
    # currently configured model/handler/mmproj combination returns
    # structurally valid, but image-INDEPENDENT, output (byte-identical
    # responses across three radically different real images AND a
    # text-only/no-image control). Defaults to "UNVERIFIED" -- callers
    # must never treat "STRUCTURED" parse_status alone as usable semantic
    # evidence; only an explicit "GROUNDED" state (never automatically
    # inferred by this projection layer, which has no way to verify
    # grounding itself) may be treated as such.
    grounding_state: Literal[
        "GROUNDED", "UNGROUNDED", "UNVERIFIED", "MODEL_HANDLER_INCOMPATIBLE",
        "MMPROJ_INCOMPATIBLE", "IMAGE_CHANNEL_UNAVAILABLE", "PROVIDER_ERROR",
    ] = "UNVERIFIED"
    # Batch L2.6D1-D Section 3, 13: the system-level downstream capability
    # state -- see ``_capability_status_for``. A "STRUCTURED" parse_status
    # or a "GROUNDED" grounding_state on an individual result is NEVER
    # sufficient by itself; this field is the one a consumer should check
    # before treating this evidence as usable.
    capability_status: Literal[
        "AVAILABLE", "PROVIDER_DEFERRED", "PROVIDER_ERROR", "INSUFFICIENT_EVIDENCE", "NOT_APPLICABLE",
    ] = "PROVIDER_DEFERRED"


_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def _as_str_tuple(value: Any) -> tuple[str, ...]:
    if isinstance(value, list):
        return tuple(str(item) for item in value)
    if isinstance(value, str) and value.strip():
        return (value,)
    return ()


def build_visual_quality_evidence(event: QCJobEvent | None) -> VisualQualityEvidence:
    """Parse the VLM adapter's structured-rubric JSON (Section 19). Never
    asks "is this good, yes/no" and never persists hidden chain-of-thought
    -- only the concise structured fields the model itself returned.

    Batch L2.6D1-D: every return path also computes ``capability_status``
    via ``_capability_status_for`` -- while ``SEMANTIC_VISUAL_QC_STATUS``
    is "DEFERRED_UNQUALIFIED" this is always "PROVIDER_DEFERRED"
    regardless of parse/grounding outcome, so no VLM output (however
    structurally valid) can be silently treated as usable evidence."""
    if event is None:
        return VisualQualityEvidence(
            parse_status="UNAVAILABLE", reason="vlm_review adapter has not been run",
            capability_status=_capability_status_for(event_status=None, parse_status="UNAVAILABLE", grounding_state="UNVERIFIED"),
        )
    if event.status == "UNAVAILABLE":
        return VisualQualityEvidence(
            parse_status="UNAVAILABLE", reason=event.error_message, grounding_state="PROVIDER_ERROR",
            capability_status=_capability_status_for(event_status="UNAVAILABLE", parse_status="UNAVAILABLE", grounding_state="PROVIDER_ERROR"),
        )
    raw_evidence = dict(event.evidence_json or {})
    provenance = _extract_vlm_provenance(raw_evidence)
    provenance["adapter_version"] = getattr(event, "adapter_version", None)
    grounding_state = str(provenance["grounding_state"])
    response_text = str(raw_evidence.get("response") or "")
    if not response_text:
        return VisualQualityEvidence(
            parse_status="UNAVAILABLE", reason="empty VLM response",
            capability_status=_capability_status_for(event_status=event.status, parse_status="UNAVAILABLE", grounding_state=grounding_state),
            **provenance,
        )
    match = _JSON_OBJECT_RE.search(response_text)
    if match is None:
        return VisualQualityEvidence(
            parse_status="UNSTRUCTURED_FALLBACK", raw_response_available=True,
            reason="VLM response did not contain a parseable JSON object",
            capability_status=_capability_status_for(event_status=event.status, parse_status="UNSTRUCTURED_FALLBACK", grounding_state=grounding_state),
            **provenance,
        )
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return VisualQualityEvidence(
            parse_status="UNSTRUCTURED_FALLBACK", raw_response_available=True,
            reason="VLM JSON object failed to parse",
            capability_status=_capability_status_for(event_status=event.status, parse_status="UNSTRUCTURED_FALLBACK", grounding_state=grounding_state),
            **provenance,
        )
    if not isinstance(parsed, dict):
        return VisualQualityEvidence(
            parse_status="UNSTRUCTURED_FALLBACK", raw_response_available=True,
            reason="VLM JSON object was not a mapping",
            capability_status=_capability_status_for(event_status=event.status, parse_status="UNSTRUCTURED_FALLBACK", grounding_state=grounding_state),
            **provenance,
        )
    return VisualQualityEvidence(
        parse_status="STRUCTURED",
        observed_characters=_as_str_tuple(parsed.get("observed_characters")),
        identity_consistency_observations=_as_str_tuple(parsed.get("identity_consistency_observations")),
        major_artifact_observations=_as_str_tuple(parsed.get("major_artifact_observations")),
        camera_observations=_as_str_tuple(parsed.get("camera_observations")),
        action_observations=_as_str_tuple(parsed.get("action_observations")),
        important_prop_observations=_as_str_tuple(parsed.get("important_prop_observations")),
        continuity_observations=_as_str_tuple(parsed.get("continuity_observations")),
        narrative_observations=_as_str_tuple(parsed.get("narrative_observations")),
        uncertainty=str(parsed.get("uncertainty")) if parsed.get("uncertainty") else None,
        raw_response_available=True,
        capability_status=_capability_status_for(event_status=event.status, parse_status="STRUCTURED", grounding_state=grounding_state),
        **provenance,
    )


def _extract_vlm_provenance(raw_evidence: dict[str, Any]) -> dict[str, Any]:
    """Batch L2.6D1 Section 31-32: pull the additive provenance fields
    ``_run_vlm`` now attaches (rubric contract version, sampled frame
    timestamps, boundary predecessor timestamps, role/scene-transition
    context, prop expectation names) so they survive projection into
    structured evidence rather than staying buried in the raw QCJobEvent
    payload. All keys are optional -- a pre-D1 single-frame response
    (missing every one of these) still parses cleanly with empty/None
    defaults."""
    prop_expectations = raw_evidence.get("prop_expectations") or []
    return {
        "rubric_contract_version": raw_evidence.get("rubric_contract_version"),
        "sampled_frame_timestamps": tuple(raw_evidence.get("frame_timestamps") or ()),
        "boundary_previous_frame_timestamps": tuple(raw_evidence.get("boundary_previous_frame_timestamps") or ()),
        "workflow_role": raw_evidence.get("workflow_role"),
        "scene_transition_mode": raw_evidence.get("scene_transition_mode"),
        "prop_expectation_names": tuple(str(p.get("name")) for p in prop_expectations if isinstance(p, dict) and p.get("name")),
        "grounding_state": raw_evidence.get("grounding_state") or "UNVERIFIED",
    }


# ---------------------------------------------------------------------------
# Narrative evidence (Sections 25-27) -- contract + qualification-only call
# ---------------------------------------------------------------------------


class NarrativeConclusion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    claim: str
    supported_by: tuple[str, ...] = Field(min_length=1)


class NarrativeEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["PASS", "REVIEW_REQUIRED", "NOT_RUN", "UNAVAILABLE"]
    conclusions: tuple[NarrativeConclusion, ...] = ()
    reason: str | None = None
    # Binding (Section 27): this evidence is MODEL_BASED and must never be
    # allowed to mutate Beat completion, Story Memory, or Actual Ending --
    # enforced by never being wired into any state-writing call site.
    mutates_story_state: bool = False


NARRATIVE_EVIDENCE_SYSTEM_PROMPT = (
    "You are a structured narrative-QC evidence extractor. You are given "
    "the Beat's required events, the Clip's compiled ClipSpec, its "
    "recognized dialogue transcript, structured visual observations, and "
    "the previous Clip's actual ending. Do not invent any observation not "
    "present in this input. For each conclusion you state, you MUST cite "
    "which specific input item supports it (e.g. 'ASR segment 2', "
    "'visual observation: camera_observations[0]', 'ClipSpec.ending_state'"
    "). Return ONLY a JSON object: "
    '{"conclusions": [{"claim": string, "supported_by": [string, ...]}, ...]}'
    ". If evidence is insufficient to support a conclusion, do not state it."
)


def build_narrative_evidence_request_messages(
    *,
    beat_required_event_ids: tuple[str, ...],
    clip_purpose: str,
    clip_spec_ending_state: str,
    asr_transcript: str,
    visual_observations: VisualQualityEvidence,
    previous_actual_ending: dict[str, Any] | None,
    story_memory_subset: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Build the exact structured-input message the qualification harness
    sends to the existing local LLM (never a new model) -- pure data
    assembly, no inference performed here."""
    user_payload = {
        "beat_required_event_ids": list(beat_required_event_ids),
        "clip_purpose": clip_purpose,
        "clip_spec_ending_state": clip_spec_ending_state,
        "asr_transcript": asr_transcript,
        "visual_observations": visual_observations.model_dump(mode="json"),
        "previous_actual_ending": previous_actual_ending or {},
        "story_memory_subset": story_memory_subset or {},
    }
    return [
        {"role": "system", "content": NARRATIVE_EVIDENCE_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(user_payload, sort_keys=True)},
    ]


def parse_narrative_evidence_response(raw_text: str) -> NarrativeEvidence:
    match = _JSON_OBJECT_RE.search(raw_text)
    if match is None:
        return NarrativeEvidence(status="UNAVAILABLE", reason="narrative response had no parseable JSON")
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return NarrativeEvidence(status="UNAVAILABLE", reason="narrative JSON failed to parse")
    raw_conclusions = parsed.get("conclusions") if isinstance(parsed, dict) else None
    if not isinstance(raw_conclusions, list):
        return NarrativeEvidence(status="UNAVAILABLE", reason="narrative response missing 'conclusions' list")
    conclusions: list[NarrativeConclusion] = []
    for item in raw_conclusions:
        if not isinstance(item, dict):
            continue
        claim = item.get("claim")
        supported_by = item.get("supported_by")
        if not isinstance(claim, str) or not claim.strip():
            continue
        if not isinstance(supported_by, list) or not supported_by:
            # Section 26: no uncited conclusion is kept.
            continue
        conclusions.append(
            NarrativeConclusion(claim=claim, supported_by=tuple(str(x) for x in supported_by))
        )
    if not conclusions:
        return NarrativeEvidence(status="REVIEW_REQUIRED", reason="no citable conclusions extracted")
    return NarrativeEvidence(status="PASS", conclusions=tuple(conclusions))


# ---------------------------------------------------------------------------
# Cross-provider evidence conflicts (Sections 29, 20)
# ---------------------------------------------------------------------------


class EvidenceConflict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    category_a: str
    check_id_a: str
    conclusion_a: str
    category_b: str
    check_id_b: str
    conclusion_b: str
    description: str


def detect_identity_vlm_conflict(
    *, visual_identity: VisualIdentityObservation, visual_quality: VisualQualityEvidence
) -> EvidenceConflict | None:
    """A conflict this specific pairing can concretely detect: InsightFace
    reports a strong deterministic match while the VLM's own identity
    observations mention a mismatch/inconsistency in free text, or vice
    versa. Section 20: recorded as a conflict, never silently resolved."""
    if visual_identity.status != "PASS" or visual_identity.representative_score is None:
        return None
    if visual_identity.representative_score < 0.80:
        return None
    mismatch_terms = ("mismatch", "inconsistent", "different character", "wrong character", "identity drift")
    flagged = [
        observation
        for observation in visual_quality.identity_consistency_observations
        if any(term in observation.lower() for term in mismatch_terms)
    ]
    if not flagged:
        return None
    return EvidenceConflict(
        category_a="FACE_IDENTITY",
        check_id_a="face_identity.visual_identity",
        conclusion_a=f"InsightFace strong match (score={visual_identity.representative_score:.3f})",
        category_b="VISUAL_QUALITY",
        check_id_b="visual_quality.vlm_structured",
        conclusion_b="; ".join(flagged),
        description="deterministic face-embedding match conflicts with VLM identity-consistency observation",
    )


def detect_lipsync_facetrack_conflict(
    *, speaker_mouth: SpeakerMouthObservation, visual_identity: VisualIdentityObservation
) -> EvidenceConflict | None:
    """SyncNet raw evidence available but face tracking itself is
    uncertain/insufficient -- the fusion cannot be trusted either way,
    surfaced explicitly rather than silently dropped."""
    if speaker_mouth.status not in {"INSUFFICIENT_EVIDENCE"} or speaker_mouth.lip_sync_track_count is None:
        return None
    if visual_identity.status != "INSUFFICIENT_EVIDENCE":
        return None
    return EvidenceConflict(
        category_a="SPEAKER_MOUTH",
        check_id_a="speaker_mouth.fusion",
        conclusion_a="SyncNet produced raw AV-offset evidence",
        category_b="FACE_IDENTITY",
        check_id_b="face_identity.visual_identity",
        conclusion_b="face tracking itself is insufficient evidence for this Clip",
        description="lip-sync evidence exists but cannot be attributed to a confidently-tracked face",
    )


# ---------------------------------------------------------------------------
# Actual-ending observation (Section 28) -- observational only, no mutation
# ---------------------------------------------------------------------------


class ActualEndingEvidence(BaseModel):
    """Observed evidence useful for a FUTURE, separate Actual Ending
    confirmation step. Binding (Section 28): this is never copied into
    ``Clip.actual_ending_state_json`` by this module or any caller of it --
    it is returned as evidence only."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    last_observed_speaker_key: str | None
    audio_state: Literal["SPEECH_OBSERVED", "SILENCE_OBSERVED", "UNKNOWN"]
    confidence: Literal["LOW", "MEDIUM", "HIGH", "UNKNOWN"]
    reason: str


def build_actual_ending_evidence(
    *, whisper_event: QCJobEvent | None, diarization: DiarizationEvidence
) -> ActualEndingEvidence:
    if whisper_event is None or whisper_event.status == "UNAVAILABLE":
        return ActualEndingEvidence(
            last_observed_speaker_key=None,
            audio_state="UNKNOWN",
            confidence="UNKNOWN",
            reason="no ASR evidence available to observe the Clip's ending",
        )
    evidence = dict(whisper_event.evidence_json or {})
    segments = [item for item in evidence.get("segments") or [] if isinstance(item, dict)]
    if not segments:
        return ActualEndingEvidence(
            last_observed_speaker_key=None,
            audio_state="SILENCE_OBSERVED",
            confidence="MEDIUM",
            reason="no ASR segments recognized near the Clip's end",
        )
    last_segment_end = max(float(item.get("end", 0.0)) for item in segments)
    last_speaker_key = None
    if diarization.turns:
        candidates_by_distance = sorted(
            diarization.turns, key=lambda turn: abs(float(turn.get("end", 0.0)) - last_segment_end)
        )
        last_speaker_key = str(candidates_by_distance[0].get("speaker")) if candidates_by_distance else None
    return ActualEndingEvidence(
        last_observed_speaker_key=last_speaker_key,
        audio_state="SPEECH_OBSERVED",
        confidence="MEDIUM" if last_speaker_key is not None else "LOW",
        reason="derived from the last recognized ASR segment and nearest diarization turn",
    )
