"""Batch L2.6B -- turn-level speaker identity + per-character speaker/mouth
fusion evidence, built without depending on pyannote cluster identity
(Batch L2.6A proved pyannote's speaker-clustering collapses H3's short
alternating dialogue turns into one anonymous cluster -- a genuine,
duration-driven model limitation, not something this batch tries to fix).

Architecture (Section 15's "combine, not replace" instruction):

    ClipSpec.dialogue_turns (expected speaker authority)
        + Whisper ASR segments (speech timing authority)
        -> TurnTimeWindow (Section 6-7)
        + SpeechBrain N-way reference competition (Section 8)
        -> VoiceReferenceCompetitionResult
        + InsightFace per-window face detections (Section 10-11)
        -> FaceTrackObservation
        + mouth-motion evidence (Section 12-14, see honesty note below)
        -> MouthActivityObservation
        -> SpeakerMouthFusionEvidence (Section 15-17)

**Honesty note on mouth activity (Sections 12-14, 21-22)**: the existing
SyncNet integration (``qc/inference_runner.py::_run_lip_sync``) has no
per-character face-track attribution -- it returns one global
``best_min_distance``/``track_count`` for the whole clip and is itself
still uncalibrated ("requires project calibration" by its own design).
Building genuine per-character SyncNet attribution would require running
SyncNet's face-track pipeline once per detected face crop, a materially
larger vision-pipeline change than fits this batch's scope. Per-character
mouth activity here is instead computed by a new, honestly-labeled
DETERMINISTIC PROXY (frame-to-frame pixel motion energy in the detected
face's lower-third region, correlated with speech timing) -- the same
honest PROXY-vs-REAL_MODEL discipline this codebase already applies to
``depth_continuity``/``visual_continuity`` (see
``post_render_quality.py::_EVALUATOR_TYPE_BY_COMPONENT``). It is never
presented as, or conflated with, a calibrated SyncNet identity claim.

This module produces EVIDENCE ONLY (Sections 15/17/30): no overall score,
no Candidate disposition, no final accept/reject threshold. Every
classification below is diagnostic; Batch M decides what to do with it.
"""

from __future__ import annotations

import itertools
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from h3_studio.production.quality_contracts import _word_tokens

# ---------------------------------------------------------------------------
# Section 6-7: turn timing authority + expected-vs-observed alignment
# ---------------------------------------------------------------------------

TurnAlignmentStatus = Literal[
    "EXPECTED_TURN_FOUND", "EXPECTED_TURN_PARTIALLY_FOUND", "MISSING_TURN", "AMBIGUOUS_ALIGNMENT"
]


class TurnTimeWindow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_id: int
    expected_speaker_key: str
    expected_text: str
    speech_start: float | None
    speech_end: float | None
    usable_duration: float
    timing_confidence: Literal["HIGH", "MEDIUM", "LOW", "NONE"]
    alignment_status: TurnAlignmentStatus
    evidence_sources: tuple[str, ...]
    matched_segment_indexes: tuple[int, ...] = ()


class UnexpectedSpeechWindow(BaseModel):
    """Real ASR speech that does not correspond to any expected dialogue
    turn (Section 7's "unexpected speech" case)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    start: float
    end: float
    observed_text: str
    matched_segment_index: int


def _overlap_ratio(expected_tokens: list[str], observed_tokens: list[str]) -> float:
    if not expected_tokens:
        return 0.0
    observed_set = set(observed_tokens)
    hits = sum(1 for token in expected_tokens if token in observed_set)
    return hits / len(expected_tokens)


def _tighten_span_with_words(
    expected_tokens: list[str], words: list[dict[str, Any]], fallback_start: float, fallback_end: float
) -> tuple[float, float, bool]:
    """Batch L2.6B-R2 Section 7-8: when a Whisper segment carries word-level
    timestamps (now preserved by qc/inference_runner.py -- see its
    ``_run_whisper`` comment), a segment spanning more than one expected
    dialogue turn (e.g. "You made it! Never missed it." as a single ASR
    segment for two alternating H3 speakers) can be tightened to just the
    contiguous word run that actually matches this turn's expected text,
    instead of handing the WHOLE segment's timing to every turn matched to
    it. Falls back to the segment's own start/end (unchanged behaviour)
    when word timestamps are absent or no clearly better span is found --
    this must never make alignment worse than the existing segment-level
    behaviour, only tighter when real evidence supports it.
    """
    usable = [w for w in words if w.get("start") is not None and w.get("end") is not None and w.get("word")]
    if not expected_tokens or not usable:
        return fallback_start, fallback_end, False
    best_start: float | None = None
    best_end: float | None = None
    best_hits = 0
    for i in range(len(usable)):
        for j in range(i, len(usable)):
            span_tokens = [t for w in usable[i : j + 1] for t in _word_tokens(str(w["word"]))]
            hits = sum(1 for token in expected_tokens if token in span_tokens)
            if hits > best_hits or (hits == best_hits and best_start is not None and (j - i) < 0):
                best_hits = hits
                best_start = float(usable[i]["start"])
                best_end = float(usable[j]["end"])
            if hits == len(expected_tokens):
                break
        if best_hits == len(expected_tokens):
            break
    if best_start is None or best_end is None or best_hits == 0:
        return fallback_start, fallback_end, False
    return best_start, best_end, True


def align_expected_turns_to_asr(
    dialogue_turns: list[dict[str, Any]], asr_segments: list[dict[str, Any]]
) -> tuple[tuple[TurnTimeWindow, ...], tuple[UnexpectedSpeechWindow, ...]]:
    """Sequential, order-preserving alignment (Section 7). Never assumes
    planned timing equals actual timing -- aligns by text/word-overlap in
    the same order dialogue_turns were authored, consuming ASR segments
    left to right so a later turn can never bind an earlier segment.

    Only segment-level ASR timestamps exist in this codebase today (no
    word-level timestamps are actually retained by
    ``qc/inference_runner.py::_run_whisper`` despite requesting
    ``word_timestamps=True`` -- see its own comment) -- alignment
    granularity is therefore per-segment, not per-word.
    """
    windows: list[TurnTimeWindow] = []
    cursor = 0
    used_segment_indexes: set[int] = set()
    for turn_id, turn in enumerate(dialogue_turns):
        speaker_key = str(turn.get("speaker_key") or "")
        expected_text = str(turn.get("text") or "")
        expected_tokens = _word_tokens(expected_text)
        best_index: int | None = None
        best_overlap = 0.0
        for index in range(cursor, len(asr_segments)):
            segment = asr_segments[index]
            observed_tokens = _word_tokens(str(segment.get("text") or ""))
            overlap = _overlap_ratio(expected_tokens, observed_tokens)
            if overlap > best_overlap:
                best_overlap = overlap
                best_index = index
        if best_index is None or best_overlap == 0.0:
            windows.append(
                TurnTimeWindow(
                    turn_id=turn_id,
                    expected_speaker_key=speaker_key,
                    expected_text=expected_text,
                    speech_start=None,
                    speech_end=None,
                    usable_duration=0.0,
                    timing_confidence="NONE",
                    alignment_status="MISSING_TURN",
                    evidence_sources=("ClipSpec.dialogue_turns",),
                )
            )
            continue
        segment = asr_segments[best_index]
        start = float(segment.get("start", 0.0))
        end = float(segment.get("end", start))
        word_tightened = False
        words = segment.get("words") or []
        if words:
            tight_start, tight_end, word_tightened = _tighten_span_with_words(
                expected_tokens, words, start, end
            )
            if word_tightened and tight_start < tight_end:
                start, end = tight_start, tight_end
        status: TurnAlignmentStatus = "EXPECTED_TURN_FOUND" if best_overlap >= 0.8 else "EXPECTED_TURN_PARTIALLY_FOUND"
        windows.append(
            TurnTimeWindow(
                turn_id=turn_id,
                expected_speaker_key=speaker_key,
                expected_text=expected_text,
                speech_start=start,
                speech_end=end,
                usable_duration=max(0.0, end - start),
                timing_confidence="HIGH" if best_overlap >= 0.8 else "MEDIUM",
                alignment_status=status,
                evidence_sources=(
                    ("ClipSpec.dialogue_turns", "whisper_timeline", "whisper_word_timestamps")
                    if word_tightened
                    else ("ClipSpec.dialogue_turns", "whisper_timeline")
                ),
                matched_segment_indexes=(best_index,),
            )
        )
        used_segment_indexes.add(best_index)
        cursor = best_index + 1

    unexpected = tuple(
        UnexpectedSpeechWindow(
            start=float(segment.get("start", 0.0)),
            end=float(segment.get("end", 0.0)),
            observed_text=str(segment.get("text") or ""),
            matched_segment_index=index,
        )
        for index, segment in enumerate(asr_segments)
        if index not in used_segment_indexes
    )
    return tuple(windows), unexpected


# ---------------------------------------------------------------------------
# Section 3-5, 8-9: short-turn voice calibration + reference competition
# ---------------------------------------------------------------------------

VoiceReliabilityState = Literal[
    "RELIABLE", "LOW_DURATION", "AMBIGUOUS_MATCH", "NO_VALID_AUDIO",
    "MULTI_SPEAKER_UNSEGMENTED", "INSUFFICIENT_EVIDENCE",
]

# Batch L2.6B Section 3-4: OBSERVED reliable-duration region from this
# batch's live duration-bucket calibration (9 durations x 3 offsets x 2
# speakers, real ffmpeg-trimmed segments of the project's own clean 15s
# voice references vs. the correct/wrong reference -- see the
# qualification report for the full table). Same-speaker vs.
# different-speaker score ranges only stop overlapping at >=1.5s in this
# real sample (below that, same-speaker scores were observed as low as
# -0.03, indistinguishable from or below different-speaker scores). This
# is an OBSERVED region, NOT a final Batch-M acceptance threshold -- used
# only to classify evidence reliability, never to accept/reject a
# Candidate.
OBSERVED_MINIMUM_RELIABLE_DURATION_SEC = 1.5
# Observed margin below which best-vs-runner-up is too close to trust
# (also evidence-classification only, not a final threshold).
OBSERVED_AMBIGUOUS_MARGIN = 0.05


class VoiceReferenceCompetitionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_id: int
    usable_duration: float
    scores_by_speaker_key: dict[str, float]
    best_match_speaker_key: str | None
    best_score: float | None
    runner_up_speaker_key: str | None
    runner_up_score: float | None
    margin: float | None
    expected_speaker_key: str
    expected_speaker_score: float | None
    expected_speaker_rank: int | None
    reliability_state: VoiceReliabilityState


def evaluate_voice_reference_competition(
    *,
    turn_id: int,
    usable_duration: float,
    expected_speaker_key: str,
    scores_by_speaker_key: dict[str, float],
    single_speaker_segment: bool,
) -> VoiceReferenceCompetitionResult:
    """Section 8-9: N-way competition, never hardcoded to two characters.
    ``scores_by_speaker_key`` is whatever the caller actually measured
    (e.g. via SpeechBrain cosine similarity against every active project
    Speaker's reference) -- this function only ranks and classifies it."""
    if not single_speaker_segment:
        return VoiceReferenceCompetitionResult(
            turn_id=turn_id, usable_duration=usable_duration, scores_by_speaker_key=scores_by_speaker_key,
            best_match_speaker_key=None, best_score=None, runner_up_speaker_key=None, runner_up_score=None,
            margin=None, expected_speaker_key=expected_speaker_key, expected_speaker_score=None,
            expected_speaker_rank=None, reliability_state="MULTI_SPEAKER_UNSEGMENTED",
        )
    if not scores_by_speaker_key:
        return VoiceReferenceCompetitionResult(
            turn_id=turn_id, usable_duration=usable_duration, scores_by_speaker_key={},
            best_match_speaker_key=None, best_score=None, runner_up_speaker_key=None, runner_up_score=None,
            margin=None, expected_speaker_key=expected_speaker_key, expected_speaker_score=None,
            expected_speaker_rank=None, reliability_state="NO_VALID_AUDIO",
        )
    ranked = sorted(scores_by_speaker_key.items(), key=lambda item: item[1], reverse=True)
    best_key, best_score = ranked[0]
    runner_up_key, runner_up_score = (ranked[1] if len(ranked) > 1 else (None, None))
    margin = (best_score - runner_up_score) if runner_up_score is not None else None
    expected_score = scores_by_speaker_key.get(expected_speaker_key)
    expected_rank = next(
        (i + 1 for i, (key, _score) in enumerate(ranked) if key == expected_speaker_key), None
    )

    if usable_duration < OBSERVED_MINIMUM_RELIABLE_DURATION_SEC:
        reliability: VoiceReliabilityState = "LOW_DURATION"
    elif margin is not None and margin < OBSERVED_AMBIGUOUS_MARGIN:
        reliability = "AMBIGUOUS_MATCH"
    else:
        reliability = "RELIABLE"

    return VoiceReferenceCompetitionResult(
        turn_id=turn_id, usable_duration=usable_duration, scores_by_speaker_key=scores_by_speaker_key,
        best_match_speaker_key=best_key, best_score=best_score, runner_up_speaker_key=runner_up_key,
        runner_up_score=runner_up_score, margin=margin, expected_speaker_key=expected_speaker_key,
        expected_speaker_score=expected_score, expected_speaker_rank=expected_rank,
        reliability_state=reliability,
    )


# ---------------------------------------------------------------------------
# Batch L2.6B-R2 Sections 5-6, 9-10: turn-content verification + segment
# purity classification. A wrong/contaminated extracted-turn segment must
# never be counted as a genuine SpeechBrain identity error (Section 6).
# ---------------------------------------------------------------------------

TurnContentState = Literal[
    "TURN_CONTENT_CONFIRMED", "TURN_CONTENT_PARTIAL", "TURN_CONTENT_CONTAMINATED",
    "TURN_CONTENT_WRONG", "TURN_CONTENT_UNVERIFIABLE",
]

SegmentQualityState = Literal[
    "CLEAN", "LOW_SPEECH_RATIO", "BOUNDARY_CONTAMINATED", "OVERLAPPING_SPEAKERS",
    "ASR_MISMATCH", "TOO_SHORT", "INSUFFICIENT_EVIDENCE",
]


def classify_turn_content(
    expected_text: str, extracted_asr_text: str | None, *, other_turn_texts: tuple[str, ...] = ()
) -> TurnContentState:
    """Section 5-6: compares the ASR transcript of the EXTRACTED turn audio
    (not the whole-clip transcript) against the expected DialogueEvent
    text. A turn whose extracted audio actually contains a *different*
    expected turn's text (boundary bleed / wrong segment matched) is
    ``TURN_CONTENT_CONTAMINATED``/``TURN_CONTENT_WRONG``, never silently
    treated as a clean same-speaker or different-speaker voice comparison.
    """
    if extracted_asr_text is None:
        return "TURN_CONTENT_UNVERIFIABLE"
    expected_tokens = _word_tokens(expected_text)
    observed_tokens = _word_tokens(extracted_asr_text)
    if not observed_tokens:
        return "TURN_CONTENT_UNVERIFIABLE"
    overlap = _overlap_ratio(expected_tokens, observed_tokens) if expected_tokens else 0.0
    other_overlaps = [
        _overlap_ratio(_word_tokens(other), observed_tokens) for other in other_turn_texts if other
    ]
    best_other = max(other_overlaps) if other_overlaps else 0.0
    if overlap >= 0.8 and best_other < 0.5:
        return "TURN_CONTENT_CONFIRMED"
    if overlap >= 0.4:
        return "TURN_CONTENT_PARTIAL"
    if best_other >= 0.5:
        return "TURN_CONTENT_WRONG" if overlap < 0.2 else "TURN_CONTENT_CONTAMINATED"
    if overlap > 0.0:
        return "TURN_CONTENT_PARTIAL"
    return "TURN_CONTENT_WRONG"


def classify_segment_quality(
    *,
    usable_duration: float,
    speech_ratio: float | None,
    turn_content_state: TurnContentState,
    leading_silence_sec: float | None = None,
    trailing_silence_sec: float | None = None,
    neighbor_overlap_risk: bool = False,
    minimum_duration_sec: float = OBSERVED_MINIMUM_RELIABLE_DURATION_SEC,
) -> SegmentQualityState:
    """Section 9-10: structured segment-quality state so a contaminated or
    low-purity turn can never masquerade as a confident voice-identity
    result. Order matters -- the worst applicable defect wins."""
    if turn_content_state in ("TURN_CONTENT_WRONG", "TURN_CONTENT_CONTAMINATED"):
        return "ASR_MISMATCH"
    if turn_content_state == "TURN_CONTENT_UNVERIFIABLE" or speech_ratio is None:
        return "INSUFFICIENT_EVIDENCE"
    if usable_duration < minimum_duration_sec:
        return "TOO_SHORT"
    if neighbor_overlap_risk:
        return "OVERLAPPING_SPEAKERS"
    if speech_ratio < 0.35:
        return "LOW_SPEECH_RATIO"
    if (leading_silence_sec is not None and leading_silence_sec > usable_duration * 0.4) or (
        trailing_silence_sec is not None and trailing_silence_sec > usable_duration * 0.4
    ):
        return "BOUNDARY_CONTAMINATED"
    return "CLEAN"


def gate_voice_competition_by_segment_quality(
    competition: VoiceReferenceCompetitionResult, segment_quality_state: SegmentQualityState
) -> VoiceReferenceCompetitionResult:
    """Section 6/19: a turn whose segment quality is anything but CLEAN
    must abstain (INSUFFICIENT_EVIDENCE), regardless of what the raw
    duration/margin-based reliability_state computed -- purity/content
    defects override duration-only reliability, they never compound with
    it into a false-confident result."""
    if segment_quality_state == "CLEAN" or competition.reliability_state in (
        "NO_VALID_AUDIO", "MULTI_SPEAKER_UNSEGMENTED",
    ):
        return competition
    return competition.model_copy(update={"reliability_state": "INSUFFICIENT_EVIDENCE"})


# ---------------------------------------------------------------------------
# Section 10-11: temporal face-track observation
# ---------------------------------------------------------------------------

FaceTrackIdentityState = Literal[
    "IDENTIFIED", "AMBIGUOUS", "OCCLUDED", "TOO_SMALL", "NOT_VISIBLE", "TRACK_LOST",
]


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


class FaceTrackObservation(BaseModel):
    """Section 10's honesty-scoped implementation: sampled-frame face
    detections within a time window, grouped per matched character --
    NOT true frame-to-frame identity tracking (no multi-object tracker is
    implemented this batch; each sampled frame is independently detected
    and matched against reference embeddings). Coverage is reported
    explicitly so this limitation is visible, never hidden behind a
    single confident-looking number (Section 25)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    track_id: str
    character_subject_key: str
    sampled_frames: int
    frames_with_face_detected: int
    frames_matched_to_character: int
    coverage_ratio: float
    best_similarity: float | None
    median_similarity: float | None
    identity_state: FaceTrackIdentityState


def build_face_track_observation(
    *, character_subject_key: str, sampled_frames: int, frame_similarities: list[float | None], match_threshold: float = 0.55
) -> FaceTrackObservation:
    detected = [value for value in frame_similarities if value is not None]
    matched = [value for value in detected if value >= match_threshold]
    coverage = (len(detected) / sampled_frames) if sampled_frames > 0 else 0.0
    best = max(detected) if detected else None
    # Batch L2.6B-R1 Section 5: classification uses the MEDIAN across
    # detected frames plus a majority-matched requirement, never the raw
    # max -- a single lucky (or false-positive) high-similarity frame must
    # never be enough to override an otherwise weak/unstable track. `best`
    # is still reported for visibility, but it no longer drives the
    # identity_state decision by itself.
    median = _median(detected) if detected else None
    majority_matched = len(matched) >= (len(detected) / 2.0) if detected else False

    near_threshold_margin = 0.1
    if sampled_frames == 0 or not detected:
        state: FaceTrackIdentityState = "NOT_VISIBLE"
    elif coverage < 0.25:
        # Thin evidence either way -- a face was detected in very few of
        # the sampled frames, so even a strong per-frame match cannot be
        # trusted as a confident identification (Section 25: low coverage
        # must never look as confident as high coverage).
        state = "OCCLUDED"
    elif median is not None and median >= match_threshold and majority_matched:
        state = "IDENTIFIED"
    elif median is not None and median >= match_threshold - near_threshold_margin:
        # Detected consistently, but the STABLE (median) similarity sits
        # just under the adapter's own match threshold, or only a
        # minority of frames actually matched -- genuinely unclear, not a
        # confident non-match either.
        state = "AMBIGUOUS"
    else:
        state = "AMBIGUOUS"

    return FaceTrackObservation(
        track_id=f"{character_subject_key}-track",
        character_subject_key=character_subject_key,
        sampled_frames=sampled_frames,
        frames_with_face_detected=len(detected),
        frames_matched_to_character=len(matched),
        coverage_ratio=round(coverage, 4),
        best_similarity=best,
        median_similarity=median,
        identity_state=state,
    )


# ---------------------------------------------------------------------------
# Section 12-14: mouth activity (DETERMINISTIC PROXY -- see module docstring)
# ---------------------------------------------------------------------------

MouthActivityState = Literal["ACTIVE", "INACTIVE", "NOT_OBSERVABLE", "AMBIGUOUS"]


class MouthActivityObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    character_subject_key: str
    window_start: float
    window_end: float
    mouth_observable: bool
    activity_state: MouthActivityState
    motion_energy: float | None
    coverage_ratio: float
    confidence: float | None
    method: Literal["DETERMINISTIC_PROXY"] = "DETERMINISTIC_PROXY"


def classify_mouth_activity(
    *, character_subject_key: str, window_start: float, window_end: float,
    motion_energy_samples: list[float | None], active_energy_threshold: float,
) -> MouthActivityObservation:
    observed = [value for value in motion_energy_samples if value is not None]
    coverage = (len(observed) / len(motion_energy_samples)) if motion_energy_samples else 0.0
    if not observed:
        return MouthActivityObservation(
            character_subject_key=character_subject_key, window_start=window_start, window_end=window_end,
            mouth_observable=False, activity_state="NOT_OBSERVABLE", motion_energy=None,
            coverage_ratio=0.0, confidence=None,
        )
    mean_energy = sum(observed) / len(observed)
    if coverage < 0.5:
        state: MouthActivityState = "AMBIGUOUS"
        confidence = coverage
    elif mean_energy >= active_energy_threshold:
        state = "ACTIVE"
        confidence = min(1.0, coverage)
    else:
        state = "INACTIVE"
        confidence = min(1.0, coverage)
    return MouthActivityObservation(
        character_subject_key=character_subject_key, window_start=window_start, window_end=window_end,
        mouth_observable=True, activity_state=state, motion_energy=round(mean_energy, 6),
        coverage_ratio=round(coverage, 4), confidence=round(confidence, 4) if confidence is not None else None,
    )


# ---------------------------------------------------------------------------
# Section 15-17: fusion evidence + structured wrong-mouth states
# ---------------------------------------------------------------------------

SpeakerMouthState = Literal[
    "CORRECT_EXPECTED_MOUTH_ACTIVE",
    "WRONG_CHARACTER_MOUTH_ACTIVE",
    "MULTIPLE_MOUTHS_ACTIVE",
    "LISTENER_SPEECHLIKE_MOUTH_ACTIVITY",
    "EXPECTED_MOUTH_NOT_ACTIVE",
    "NO_MOUTH_OBSERVABLE",
    "AMBIGUOUS_TRACKING",
    "VOICE_MOUTH_CONFLICT",
    "INSUFFICIENT_EVIDENCE",
]


class EvidenceConflictRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    description: str
    voice_says: str | None
    mouth_says: str | None
    expected: str


class SpeakerMouthFusionEvidence(BaseModel):
    """Section 15: combines, never replaces, each provider's own evidence.
    Evidence only -- no field here is, or feeds directly into, a Candidate
    disposition."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_id: int
    expected_speaker_key: str
    voice: VoiceReferenceCompetitionResult
    visible_characters: tuple[str, ...]
    expected_character_visible: bool
    face_tracks: tuple[FaceTrackObservation, ...]
    expected_character_mouth_activity: MouthActivityObservation | None
    listener_mouth_activity: tuple[MouthActivityObservation, ...]
    simultaneously_active_mouth_count: int
    states: tuple[SpeakerMouthState, ...]
    conflicts: tuple[EvidenceConflictRecord, ...]
    coverage: float
    confidence: float | None


def build_speaker_mouth_fusion_evidence(
    *,
    turn: TurnTimeWindow,
    voice: VoiceReferenceCompetitionResult,
    expected_character_subject_key: str,
    face_tracks: tuple[FaceTrackObservation, ...],
    expected_character_mouth: MouthActivityObservation | None,
    listener_mouths: tuple[MouthActivityObservation, ...],
) -> SpeakerMouthFusionEvidence:
    visible_characters = tuple(
        track.character_subject_key for track in face_tracks if track.identity_state == "IDENTIFIED"
    )
    expected_visible = expected_character_subject_key in visible_characters

    active_mouths = [
        m for m in (expected_character_mouth, *listener_mouths) if m is not None and m.activity_state == "ACTIVE"
    ]
    simultaneously_active = len(active_mouths)

    states: list[SpeakerMouthState] = []
    conflicts: list[EvidenceConflictRecord] = []

    if not expected_visible:
        states.append("NO_MOUTH_OBSERVABLE" if not visible_characters else "AMBIGUOUS_TRACKING")
    elif expected_character_mouth is None or not expected_character_mouth.mouth_observable:
        states.append("NO_MOUTH_OBSERVABLE")
    elif expected_character_mouth.activity_state == "ACTIVE":
        states.append("CORRECT_EXPECTED_MOUTH_ACTIVE")
    elif expected_character_mouth.activity_state == "INACTIVE":
        states.append("EXPECTED_MOUTH_NOT_ACTIVE")
    else:
        states.append("AMBIGUOUS_TRACKING")

    wrong_mouth_active = [
        m for m in listener_mouths if m.activity_state == "ACTIVE" and m.character_subject_key != expected_character_subject_key
    ]
    if wrong_mouth_active:
        states.append("WRONG_CHARACTER_MOUTH_ACTIVE")
    listener_speechlike = [
        m for m in listener_mouths if m.activity_state == "ACTIVE"
    ]
    if listener_speechlike:
        states.append("LISTENER_SPEECHLIKE_MOUTH_ACTIVITY")
    if simultaneously_active > 1:
        states.append("MULTIPLE_MOUTHS_ACTIVE")

    if voice.reliability_state == "RELIABLE" and voice.best_match_speaker_key is not None:
        if voice.best_match_speaker_key != expected_character_subject_key and "CORRECT_EXPECTED_MOUTH_ACTIVE" in states:
            conflicts.append(
                EvidenceConflictRecord(
                    description="voice best-match disagrees with mouth-active character",
                    voice_says=voice.best_match_speaker_key,
                    mouth_says=expected_character_subject_key,
                    expected=expected_character_subject_key,
                )
            )
            states.append("VOICE_MOUTH_CONFLICT")
        if voice.best_match_speaker_key == expected_character_subject_key and "WRONG_CHARACTER_MOUTH_ACTIVE" in states and "CORRECT_EXPECTED_MOUTH_ACTIVE" not in states:
            conflicts.append(
                EvidenceConflictRecord(
                    description="voice agrees with expected speaker but a different character's mouth is active",
                    voice_says=voice.best_match_speaker_key,
                    mouth_says=",".join(m.character_subject_key for m in wrong_mouth_active),
                    expected=expected_character_subject_key,
                )
            )
            states.append("VOICE_MOUTH_CONFLICT")

    if voice.reliability_state in {"NO_VALID_AUDIO", "INSUFFICIENT_EVIDENCE"} and not states:
        states.append("INSUFFICIENT_EVIDENCE")
    if not states:
        states.append("INSUFFICIENT_EVIDENCE")

    coverages = [track.coverage_ratio for track in face_tracks] + (
        [expected_character_mouth.coverage_ratio] if expected_character_mouth is not None else []
    )
    coverage = sum(coverages) / len(coverages) if coverages else 0.0
    confidences = [c for c in (expected_character_mouth.confidence if expected_character_mouth else None,) if c is not None]
    confidence = sum(confidences) / len(confidences) if confidences else None

    return SpeakerMouthFusionEvidence(
        turn_id=turn.turn_id,
        expected_speaker_key=turn.expected_speaker_key,
        voice=voice,
        visible_characters=visible_characters,
        expected_character_visible=expected_visible,
        face_tracks=face_tracks,
        expected_character_mouth_activity=expected_character_mouth,
        listener_mouth_activity=listener_mouths,
        simultaneously_active_mouth_count=simultaneously_active,
        states=tuple(dict.fromkeys(states)),
        conflicts=tuple(conflicts),
        coverage=round(coverage, 4),
        confidence=round(confidence, 4) if confidence is not None else None,
    )


# ---------------------------------------------------------------------------
# Section 18-19: same-speaker continuation vs. cross-speaker handoff
# ---------------------------------------------------------------------------

SpeakerTransitionType = Literal["SAME_SPEAKER_CONTINUATION", "CROSS_SPEAKER_HANDOFF", "NOT_APPLICABLE"]


class SpeakerTransitionEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    transition_type: SpeakerTransitionType
    previous_speaker_key: str | None
    current_speaker_key: str | None
    previous_turn_ended: float | None
    current_turn_started: float | None
    silence_gap: float | None
    handoff_evidence_note: str


def classify_speaker_transition(
    previous_turn: TurnTimeWindow | None, current_turn: TurnTimeWindow
) -> SpeakerTransitionEvidence:
    """Sections 18-19. Uses only expected-speaker-key + ASR-derived turn
    timing -- never pyannote cluster identity."""
    if previous_turn is None:
        return SpeakerTransitionEvidence(
            transition_type="NOT_APPLICABLE", previous_speaker_key=None,
            current_speaker_key=current_turn.expected_speaker_key,
            previous_turn_ended=None, current_turn_started=current_turn.speech_start,
            silence_gap=None, handoff_evidence_note="first turn in this Clip -- no predecessor to compare",
        )
    gap = (
        current_turn.speech_start - previous_turn.speech_end
        if current_turn.speech_start is not None and previous_turn.speech_end is not None
        else None
    )
    if previous_turn.expected_speaker_key == current_turn.expected_speaker_key:
        return SpeakerTransitionEvidence(
            transition_type="SAME_SPEAKER_CONTINUATION",
            previous_speaker_key=previous_turn.expected_speaker_key,
            current_speaker_key=current_turn.expected_speaker_key,
            previous_turn_ended=previous_turn.speech_end, current_turn_started=current_turn.speech_start,
            silence_gap=gap,
            handoff_evidence_note=(
                "same expected speaker continues -- no speaker-change silence protocol required"
            ),
        )
    return SpeakerTransitionEvidence(
        transition_type="CROSS_SPEAKER_HANDOFF",
        previous_speaker_key=previous_turn.expected_speaker_key,
        current_speaker_key=current_turn.expected_speaker_key,
        previous_turn_ended=previous_turn.speech_end, current_turn_started=current_turn.speech_start,
        silence_gap=gap,
        handoff_evidence_note=(
            f"expected speaker changes ({previous_turn.expected_speaker_key} -> "
            f"{current_turn.expected_speaker_key}); silence_gap={gap}"
        ),
    )


def build_all_speaker_transitions(turns: tuple[TurnTimeWindow, ...]) -> tuple[SpeakerTransitionEvidence, ...]:
    results = [classify_speaker_transition(None, turns[0])] if turns else []
    for previous, current in itertools.pairwise(turns):
        results.append(classify_speaker_transition(previous, current))
    return tuple(results)


# ---------------------------------------------------------------------------
# Batch L2.6B-R2 Sections 15, 21-22: ground-truth provenance + provider
# role decision. Evidence only -- this module never gates a Candidate
# disposition; it only tells Batch M which voice-identity evidence class
# it is allowed to trust as a hard automatic authority.
# ---------------------------------------------------------------------------

GroundTruthProvenance = Literal[
    "REFERENCE_CONTROL", "HUMAN_APPROVED_EXPECTED_SPEAKER", "MEDIA_CONTROL",
    "PRODUCTION_INTENT_UNVERIFIED",
]

H3TurnVoiceIdentityProviderRole = Literal["AUTOMATIC_DECISION_READY", "DIAGNOSTIC_ONLY"]

# Section 20: reporting "0 wrong out of 1" is not a meaningful accuracy
# claim -- a single qualified sample cannot certify a provider as a hard
# automatic-decision authority no matter how correct it happens to be.
# This floor is about SAMPLE SIZE, independent of the accuracy/high-
# confidence-wrong checks below.
MINIMUM_CLEAN_RELIABLE_SAMPLE_FOR_AUTOMATIC_READY = 5


def decide_h3_turn_voice_identity_provider_role(
    *, high_confidence_wrong_speaker_count: int, clean_reliable_turn_count: int, correct_top1_count: int
) -> H3TurnVoiceIdentityProviderRole:
    """Section 21-22: any clean, duration-qualified turn that confidently
    ranks the WRONG speaker first disqualifies ECAPA voice identity from
    being a hard automatic-QC authority for H3-generated turns -- this is
    an acceptable, honestly-reported scientific result, not a threshold to
    tune away. Also requires the CLEAN/RELIABLE subset to actually be
    right most of the time, not merely absent of wrong-with-confidence
    turns (Section 20: abstaining on everything is not a pass either), AND
    requires enough qualified samples to make that accuracy claim
    meaningful in the first place."""
    if high_confidence_wrong_speaker_count > 0:
        return "DIAGNOSTIC_ONLY"
    if clean_reliable_turn_count < MINIMUM_CLEAN_RELIABLE_SAMPLE_FOR_AUTOMATIC_READY:
        return "DIAGNOSTIC_ONLY"
    if correct_top1_count / clean_reliable_turn_count < 0.8:
        return "DIAGNOSTIC_ONLY"
    return "AUTOMATIC_DECISION_READY"
