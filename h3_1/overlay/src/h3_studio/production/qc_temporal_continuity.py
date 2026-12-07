"""Batch L2.6C -- cross-clip temporal continuity + scene-boundary evidence.

Compares the previous APPROVED canonical Candidate's TAIL window against
the current Candidate's HEAD window across multiple independent
dimensions (identity, coarse spatial position, motion, visual appearance,
audio boundary, speaker boundary). Every dimension is EVIDENCE ONLY: no
overall score, no Candidate accept/reject decision, no auto-retry/
approve/canonical wiring (Batch M's scope).

Architecture (mirrors ``qc_speaker_mouth_fusion.py``'s proven style):
    role/scene-transition-mode authority (``workflow_selection.py`` /
    ``domain/enums.py``, resolved by the caller -- this module never
    re-derives it)
        + explicit APPROVED canonical predecessor (``domain/invariants.py
          ::resolve_continuation_source`` -- resolved by the caller, this
          module never falls back to "latest Candidate")
        + tail/head TemporalWindowConfig (Section 33 -- seconds + FPS,
          never a hardcoded frame count)
        -> per-dimension classifiers (pure functions, each independently
           testable, each reusing an ALREADY-qualified evidence authority
           -- R1's face-identity, R3's speaker-mouth fusion, RAFT/motion
           proxy, existing luminance/audio measurements)
        -> TemporalContinuityEvidence (Section 31 -- dimensional, never
           collapsed into one scalar; conflicts preserved, never forced
           into a single verdict)

This module performs NO I/O, NO database access, and NO heavy-model
inference itself -- every input is an already-measured value the caller
(a QCEvidenceBundle builder, or a qualification script exercising the
existing isolated worker boundary exactly as R1-R3 did) supplies. This is
the same structural discipline already regression-tested for
``qc_speaker_mouth_fusion.py`` (no sqlalchemy/os import).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from h3_studio.domain.enums import SceneTransitionMode, WorkflowRole
from h3_studio.production.qc_speaker_mouth_fusion import (
    FaceTrackObservation,
    MouthActivityObservation,
    TurnTimeWindow,
)

# ---------------------------------------------------------------------------
# Section 6, 33: temporal window configuration -- seconds + FPS aware,
# never a hardcoded frame count.
# ---------------------------------------------------------------------------


class TemporalWindowConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    window_seconds: float = 1.5
    min_samples: int = 4
    max_samples: int = 16
    # Target sampling density (samples per second of window); clamped by
    # min/max_samples and by the number of frames actually available.
    target_samples_per_sec: float = 6.0


DEFAULT_CONTINUITY_WINDOW_CONFIG = TemporalWindowConfig()


class WindowSpec(BaseModel):
    """Section 6: recorded per-window provenance -- Batch M must never
    have to guess what interval was actually examined."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    edge: Literal["HEAD", "TAIL"]
    source_duration_sec: float
    fps: float
    start: float
    end: float
    requested_window_sec: float
    sample_count: int
    coverage_limited: bool


def compute_temporal_window(
    *, edge: Literal["HEAD", "TAIL"], source_duration_sec: float, fps: float,
    config: TemporalWindowConfig = DEFAULT_CONTINUITY_WINDOW_CONFIG,
) -> WindowSpec:
    """Section 6-7, 33: extracts a TAIL window from the previous canonical
    (last N seconds) or a HEAD window from the current Candidate (first N
    seconds) -- never a single boundary frame, never an unconditional
    "8 frames" assumption. When the source is shorter than the configured
    window, the window is honestly clamped to what actually exists
    (``coverage_limited=True``), never silently extended or fabricated.
    """
    if source_duration_sec <= 0 or fps <= 0:
        return WindowSpec(
            edge=edge, source_duration_sec=max(0.0, source_duration_sec), fps=max(0.0, fps),
            start=0.0, end=0.0, requested_window_sec=config.window_seconds,
            sample_count=0, coverage_limited=True,
        )
    window_sec = min(config.window_seconds, source_duration_sec)
    coverage_limited = window_sec < config.window_seconds
    if edge == "TAIL":
        start, end = max(0.0, source_duration_sec - window_sec), source_duration_sec
    else:
        start, end = 0.0, window_sec
    available_frames = max(1, round(window_sec * fps))
    target = max(1, round(window_sec * config.target_samples_per_sec))
    sample_count = max(config.min_samples, min(config.max_samples, target, available_frames))
    return WindowSpec(
        edge=edge, source_duration_sec=source_duration_sec, fps=fps, start=start, end=end,
        requested_window_sec=config.window_seconds, sample_count=sample_count,
        coverage_limited=coverage_limited,
    )


# ---------------------------------------------------------------------------
# Section 8, 20-21: character identity continuity (reuses R1's face
# identity authority -- FaceTrackObservation -- never a new matcher).
# ---------------------------------------------------------------------------

IdentityContinuityState = Literal[
    "IDENTITY_PRESERVED", "IDENTITY_MISMATCH", "CHARACTER_DISAPPEARED",
    "NEW_UNEXPECTED_CHARACTER", "INSUFFICIENT_EVIDENCE", "NOT_APPLICABLE",
]


class CharacterIdentityContinuity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    character_subject_key: str
    visible_previous: bool
    visible_current: bool
    previous_track: FaceTrackObservation | None
    current_track: FaceTrackObservation | None
    state: IdentityContinuityState


class IdentityContinuityEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    characters: tuple[CharacterIdentityContinuity, ...]
    expected_characters_previous: tuple[str, ...]
    expected_characters_current: tuple[str, ...]
    disappeared_characters: tuple[str, ...]
    unexpected_new_characters: tuple[str, ...]
    overall_state: IdentityContinuityState


def _character_state(track: FaceTrackObservation | None) -> tuple[bool, IdentityContinuityState]:
    if track is None:
        return False, "INSUFFICIENT_EVIDENCE"
    if track.identity_state == "IDENTIFIED":
        return True, "IDENTITY_PRESERVED"
    if track.identity_state in ("NOT_VISIBLE", "TRACK_LOST"):
        return False, "INSUFFICIENT_EVIDENCE"
    return True, "INSUFFICIENT_EVIDENCE"  # AMBIGUOUS/OCCLUDED/TOO_SMALL -- visible but unconfident


def classify_identity_continuity(
    *,
    expected_characters_previous: tuple[str, ...],
    expected_characters_current: tuple[str, ...],
    previous_tracks: dict[str, FaceTrackObservation | None],
    current_tracks: dict[str, FaceTrackObservation | None],
) -> IdentityContinuityEvidence:
    """Section 8, 20: NEVER uses screen side/position as identity -- every
    track here is already keyed by ``character_subject_key`` (the same
    Subject <-> Character authority R1's ``resolve_face_identity_per_
    character`` uses), not by left/right or track index."""
    all_characters = tuple(dict.fromkeys((*expected_characters_previous, *expected_characters_current)))
    entries: list[CharacterIdentityContinuity] = []
    disappeared: list[str] = []
    new_unexpected: list[str] = []
    for character in all_characters:
        previous_track = previous_tracks.get(character)
        current_track = current_tracks.get(character)
        was_expected_previous = character in expected_characters_previous
        was_expected_current = character in expected_characters_current
        visible_previous, prev_state = _character_state(previous_track)
        visible_current, curr_state = _character_state(current_track)

        if not was_expected_previous and was_expected_current and visible_current:
            new_unexpected.append(character)

        if visible_previous and prev_state == "IDENTITY_PRESERVED":
            # A character genuinely present in the previous tail is
            # evaluated for disappearance regardless of whether the
            # CURRENT ClipSpec still lists them as expected -- a real
            # absence is itself the continuity-relevant observation.
            if visible_current and curr_state == "IDENTITY_PRESERVED":
                state: IdentityContinuityState = "IDENTITY_PRESERVED"
            elif visible_current:
                state = "INSUFFICIENT_EVIDENCE"
            else:
                state = "CHARACTER_DISAPPEARED"
                disappeared.append(character)
        elif not was_expected_previous and not was_expected_current:
            state = "NOT_APPLICABLE"
        else:
            # Not confidently visible previously -- cannot claim mismatch
            # or preservation, only abstain (Section 28: low observability
            # must never become discontinuity).
            state = "INSUFFICIENT_EVIDENCE"

        entries.append(CharacterIdentityContinuity(
            character_subject_key=character, visible_previous=visible_previous,
            visible_current=visible_current, previous_track=previous_track,
            current_track=current_track, state=state,
        ))

    states = [e.state for e in entries if e.state != "NOT_APPLICABLE"]
    if not states:
        overall: IdentityContinuityState = "NOT_APPLICABLE"
    elif disappeared:
        overall = "CHARACTER_DISAPPEARED"
    elif any(s == "IDENTITY_MISMATCH" for s in states):
        overall = "IDENTITY_MISMATCH"
    elif all(s == "IDENTITY_PRESERVED" for s in states):
        overall = "IDENTITY_PRESERVED"
    else:
        overall = "INSUFFICIENT_EVIDENCE"

    return IdentityContinuityEvidence(
        characters=tuple(entries), expected_characters_previous=expected_characters_previous,
        expected_characters_current=expected_characters_current,
        disappeared_characters=tuple(disappeared), unexpected_new_characters=tuple(new_unexpected),
        overall_state=overall,
    )


# ---------------------------------------------------------------------------
# Section 9: coarse spatial continuity -- position independence preserved
# (screen side/order is reported as evidence, never used as identity).
# ---------------------------------------------------------------------------

SpatialContinuityState = Literal[
    "STABLE", "POSITION_SHIFT_OBSERVED", "INSUFFICIENT_EVIDENCE", "NOT_APPLICABLE",
]


class CoarseSpatialObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    character_subject_key: str
    normalized_center_x: float | None
    normalized_center_y: float | None
    relative_scale: float | None
    visible: bool


class SpatialContinuityEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    previous: tuple[CoarseSpatialObservation, ...]
    current: tuple[CoarseSpatialObservation, ...]
    screen_order_previous: tuple[str, ...]
    screen_order_current: tuple[str, ...]
    screen_order_changed: bool
    large_position_shift_subjects: tuple[str, ...]
    state: SpatialContinuityState


def classify_spatial_continuity(
    *,
    previous: dict[str, CoarseSpatialObservation],
    current: dict[str, CoarseSpatialObservation],
    large_shift_threshold: float = 0.35,
) -> SpatialContinuityEvidence:
    """Section 9: a legitimate camera pan or a character crossing the
    frame (real fixture: Clip 11->12 SPATIAL_CROSSING, characters swap
    screen sides) is recorded as evidence, never mislabeled as an
    identity swap -- screen order is reported SEPARATELY from identity
    continuity (which is keyed only by ``character_subject_key``)."""
    shared = [key for key in previous if key in current]
    order_previous = tuple(sorted(
        (k for k, v in previous.items() if v.visible and v.normalized_center_x is not None),
        key=lambda k: previous[k].normalized_center_x or 0.0,
    ))
    order_current = tuple(sorted(
        (k for k, v in current.items() if v.visible and v.normalized_center_x is not None),
        key=lambda k: current[k].normalized_center_x or 0.0,
    ))
    large_shift: list[str] = []
    usable = 0
    for key in shared:
        prev_obs, curr_obs = previous[key], current[key]
        if not prev_obs.visible or not curr_obs.visible:
            continue
        if prev_obs.normalized_center_x is None or curr_obs.normalized_center_x is None:
            continue
        usable += 1
        dx = abs(prev_obs.normalized_center_x - curr_obs.normalized_center_x)
        dy = abs((prev_obs.normalized_center_y or 0.0) - (curr_obs.normalized_center_y or 0.0))
        if (dx * dx + dy * dy) ** 0.5 >= large_shift_threshold:
            large_shift.append(key)

    if not shared:
        state: SpatialContinuityState = "NOT_APPLICABLE"
    elif usable == 0:
        state = "INSUFFICIENT_EVIDENCE"
    elif large_shift:
        state = "POSITION_SHIFT_OBSERVED"
    else:
        state = "STABLE"

    return SpatialContinuityEvidence(
        previous=tuple(previous.values()), current=tuple(current.values()),
        screen_order_previous=order_previous, screen_order_current=order_current,
        screen_order_changed=order_previous != order_current and bool(order_previous) and bool(order_current),
        large_position_shift_subjects=tuple(large_shift), state=state,
    )


# ---------------------------------------------------------------------------
# Section 10: motion continuity -- RAFT/motion-proxy stays DIAGNOSTIC_ONLY.
# ---------------------------------------------------------------------------

MotionContinuityState = Literal[
    "PLAUSIBLE", "LARGE_DISCONTINUITY_PROXY", "INSUFFICIENT_EVIDENCE", "NOT_APPLICABLE",
]


class MotionContinuityEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    raft_role: Literal["DIAGNOSTIC_ONLY"] = "DIAGNOSTIC_ONLY"
    previous_tail_flow_magnitude: float | None
    current_head_flow_magnitude: float | None
    flow_discontinuity_ratio: float | None
    state: MotionContinuityState
    note: str


def classify_motion_continuity(
    *, previous_tail_flow_magnitude: float | None, current_head_flow_magnitude: float | None,
    discontinuity_ratio_threshold: float = 3.0,
) -> MotionContinuityEvidence:
    """Section 10, 18: RAFT/optical-flow evidence is diagnostic-only proxy
    evidence (already established: RAFT calibration found no clean
    accept/reject separation, LF2-R4T-F13) -- large flow legitimately
    occurs during normal camera motion or character movement and must
    never alone become a hard continuity truth."""
    if previous_tail_flow_magnitude is None or current_head_flow_magnitude is None:
        return MotionContinuityEvidence(
            previous_tail_flow_magnitude=previous_tail_flow_magnitude,
            current_head_flow_magnitude=current_head_flow_magnitude, flow_discontinuity_ratio=None,
            state="INSUFFICIENT_EVIDENCE", note="RAFT/motion-proxy evidence unavailable for one or both windows",
        )
    baseline = max(previous_tail_flow_magnitude, 1e-6)
    ratio = current_head_flow_magnitude / baseline
    if ratio >= discontinuity_ratio_threshold or ratio <= 1.0 / discontinuity_ratio_threshold:
        state: MotionContinuityState = "LARGE_DISCONTINUITY_PROXY"
        note = (
            "large motion-magnitude change between tail and head is DIAGNOSTIC "
            "evidence only -- camera motion, character movement, and normal "
            "temporal evolution can all legitimately produce this; never a "
            "hard continuity truth by itself"
        )
    else:
        state = "PLAUSIBLE"
        note = "motion magnitude is within the observed plausible range across the boundary"
    return MotionContinuityEvidence(
        previous_tail_flow_magnitude=previous_tail_flow_magnitude,
        current_head_flow_magnitude=current_head_flow_magnitude, flow_discontinuity_ratio=ratio,
        state=state, note=note,
    )


# ---------------------------------------------------------------------------
# Section 11-13: visual appearance continuity (luminance/color/hard-cut
# proxy). Role-aware: NEW_SCENE_REESTABLISH does not treat a legitimate
# reset as a defect.
# ---------------------------------------------------------------------------

AppearanceContinuityState = Literal[
    "STABLE", "LARGE_APPEARANCE_JUMP_PROXY", "SCENE_RESET_OBSERVED",
    "BLACK_OR_CORRUPT_OPENING", "INSUFFICIENT_EVIDENCE", "NOT_APPLICABLE",
]


class VisualAppearanceContinuityEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    previous_tail_luminance_mean: float | None
    current_head_luminance_mean: float | None
    luminance_delta: float | None
    previous_tail_hue_mean: float | None
    current_head_hue_mean: float | None
    hue_delta: float | None
    black_frame_opening_detected: bool
    state: AppearanceContinuityState
    role_requires_visual_continuity: bool


def classify_appearance_continuity(
    *,
    previous_tail_luminance_mean: float | None, current_head_luminance_mean: float | None,
    previous_tail_hue_mean: float | None, current_head_hue_mean: float | None,
    black_frame_opening_detected: bool,
    role_requires_visual_continuity: bool,
    luminance_jump_threshold: float = 60.0,
    hue_jump_threshold: float = 60.0,
) -> VisualAppearanceContinuityEvidence:
    """Sections 11-13: reuses the same luminance/hue delta proxy already
    qualified in ``post_render_quality.py::visual_continuity_quality``
    conceptually (magnitude-of-jump heuristic), computed here over
    caller-supplied WINDOW summary statistics rather than a single
    boundary-frame pair. Section 5C: when the caller has already
    determined this transition does not require strong visual continuity
    (NEW_SCENE_REESTABLISH), an observed large jump is reported as an
    intentional ``SCENE_RESET_OBSERVED``, not a defect."""
    if black_frame_opening_detected:
        return VisualAppearanceContinuityEvidence(
            previous_tail_luminance_mean=previous_tail_luminance_mean,
            current_head_luminance_mean=current_head_luminance_mean, luminance_delta=None,
            previous_tail_hue_mean=previous_tail_hue_mean, current_head_hue_mean=current_head_hue_mean,
            hue_delta=None, black_frame_opening_detected=True, state="BLACK_OR_CORRUPT_OPENING",
            role_requires_visual_continuity=role_requires_visual_continuity,
        )
    if previous_tail_luminance_mean is None or current_head_luminance_mean is None:
        return VisualAppearanceContinuityEvidence(
            previous_tail_luminance_mean=previous_tail_luminance_mean,
            current_head_luminance_mean=current_head_luminance_mean, luminance_delta=None,
            previous_tail_hue_mean=previous_tail_hue_mean, current_head_hue_mean=current_head_hue_mean,
            hue_delta=None, black_frame_opening_detected=False, state="INSUFFICIENT_EVIDENCE",
            role_requires_visual_continuity=role_requires_visual_continuity,
        )
    luminance_delta = abs(current_head_luminance_mean - previous_tail_luminance_mean)
    hue_delta = (
        abs(current_head_hue_mean - previous_tail_hue_mean)
        if previous_tail_hue_mean is not None and current_head_hue_mean is not None
        else None
    )
    jump = luminance_delta >= luminance_jump_threshold or (hue_delta is not None and hue_delta >= hue_jump_threshold)
    if not jump:
        state: AppearanceContinuityState = "STABLE"
    elif role_requires_visual_continuity:
        state = "LARGE_APPEARANCE_JUMP_PROXY"
    else:
        state = "SCENE_RESET_OBSERVED"
    return VisualAppearanceContinuityEvidence(
        previous_tail_luminance_mean=previous_tail_luminance_mean,
        current_head_luminance_mean=current_head_luminance_mean, luminance_delta=luminance_delta,
        previous_tail_hue_mean=previous_tail_hue_mean, current_head_hue_mean=current_head_hue_mean,
        hue_delta=hue_delta, black_frame_opening_detected=False, state=state,
        role_requires_visual_continuity=role_requires_visual_continuity,
    )


# ---------------------------------------------------------------------------
# Section 14, 17: audio boundary continuity.
# ---------------------------------------------------------------------------

AudioBoundaryState = Literal[
    "CONSISTENT", "UNEXPECTED_LEADING_SPEECH", "UNEXPECTED_TRAILING_SPEECH",
    "INSUFFICIENT_EVIDENCE", "NOT_APPLICABLE",
]


class AudioBoundaryContinuityEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    previous_tail_speech_ratio: float | None
    current_head_speech_ratio: float | None
    expected_silence_sec: float | None
    observed_silence_gap_sec: float | None
    unexpected_leading_speech: bool
    unexpected_trailing_speech: bool
    state: AudioBoundaryState


def classify_audio_boundary_continuity(
    *,
    previous_tail_speech_ratio: float | None, current_head_speech_ratio: float | None,
    expected_silence_sec: float | None = None, observed_silence_gap_sec: float | None = None,
    speech_ratio_threshold: float = 0.35,
) -> AudioBoundaryContinuityEvidence:
    """Section 14, 17: never assumes silence when no evidence exists
    (both ratios None -> INSUFFICIENT_EVIDENCE, not CONSISTENT)."""
    if previous_tail_speech_ratio is None and current_head_speech_ratio is None:
        return AudioBoundaryContinuityEvidence(
            previous_tail_speech_ratio=None, current_head_speech_ratio=None,
            expected_silence_sec=expected_silence_sec, observed_silence_gap_sec=observed_silence_gap_sec,
            unexpected_leading_speech=False, unexpected_trailing_speech=False, state="INSUFFICIENT_EVIDENCE",
        )
    unexpected_trailing = (
        expected_silence_sec is not None and expected_silence_sec > 0
        and previous_tail_speech_ratio is not None and previous_tail_speech_ratio >= speech_ratio_threshold
    )
    unexpected_leading = (
        expected_silence_sec is not None and expected_silence_sec > 0
        and current_head_speech_ratio is not None and current_head_speech_ratio >= speech_ratio_threshold
    )
    if unexpected_trailing:
        state: AudioBoundaryState = "UNEXPECTED_TRAILING_SPEECH"
    elif unexpected_leading:
        state = "UNEXPECTED_LEADING_SPEECH"
    else:
        state = "CONSISTENT"
    return AudioBoundaryContinuityEvidence(
        previous_tail_speech_ratio=previous_tail_speech_ratio, current_head_speech_ratio=current_head_speech_ratio,
        expected_silence_sec=expected_silence_sec, observed_silence_gap_sec=observed_silence_gap_sec,
        unexpected_leading_speech=unexpected_leading, unexpected_trailing_speech=unexpected_trailing, state=state,
    )


# ---------------------------------------------------------------------------
# Section 15-16: speaker-boundary continuity (role-aware same-speaker vs
# cross-speaker), reusing TurnTimeWindow/MouthActivityObservation shapes.
# ---------------------------------------------------------------------------

SpeakerBoundaryTransitionType = Literal[
    "SAME_SPEAKER_CONTINUATION", "CROSS_SPEAKER_HANDOFF", "NOT_APPLICABLE", "UNKNOWN",
]


class SpeakerBoundaryContinuityEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    transition_type: SpeakerBoundaryTransitionType
    previous_speaker_key: str | None
    current_speaker_key: str | None
    previous_speaker_mouth: MouthActivityObservation | None
    current_speaker_mouth: MouthActivityObservation | None
    silence_gap_sec: float | None
    note: str


def classify_speaker_boundary_continuity(
    *,
    previous_last_turn: TurnTimeWindow | None,
    current_first_turn: TurnTimeWindow | None,
    previous_speaker_mouth: MouthActivityObservation | None = None,
    current_speaker_mouth: MouthActivityObservation | None = None,
) -> SpeakerBoundaryContinuityEvidence:
    """Section 15-16: SAME_SPEAKER_CONTINUATION must NOT require a
    speaker-change handoff silence (Batch K's continuation obligations).
    CROSS_SPEAKER_HANDOFF reuses R3's real mouth-activity evidence
    (previous speaker's mouth stopping, new speaker's mouth starting) --
    never pyannote cluster identity (frozen conclusion)."""
    if previous_last_turn is None or current_first_turn is None:
        return SpeakerBoundaryContinuityEvidence(
            transition_type="NOT_APPLICABLE", previous_speaker_key=previous_last_turn.expected_speaker_key if previous_last_turn else None,
            current_speaker_key=current_first_turn.expected_speaker_key if current_first_turn else None,
            previous_speaker_mouth=previous_speaker_mouth, current_speaker_mouth=current_speaker_mouth,
            silence_gap_sec=None, note="no dialogue turn on one or both sides of the boundary -- not applicable",
        )
    gap = (
        current_first_turn.speech_start - previous_last_turn.speech_end
        if current_first_turn.speech_start is not None and previous_last_turn.speech_end is not None
        else None
    )
    if previous_last_turn.expected_speaker_key == current_first_turn.expected_speaker_key:
        return SpeakerBoundaryContinuityEvidence(
            transition_type="SAME_SPEAKER_CONTINUATION",
            previous_speaker_key=previous_last_turn.expected_speaker_key,
            current_speaker_key=current_first_turn.expected_speaker_key,
            previous_speaker_mouth=previous_speaker_mouth, current_speaker_mouth=current_speaker_mouth,
            silence_gap_sec=gap,
            note="same expected speaker continues across the Clip boundary -- no handoff-silence requirement applies",
        )
    return SpeakerBoundaryContinuityEvidence(
        transition_type="CROSS_SPEAKER_HANDOFF",
        previous_speaker_key=previous_last_turn.expected_speaker_key,
        current_speaker_key=current_first_turn.expected_speaker_key,
        previous_speaker_mouth=previous_speaker_mouth, current_speaker_mouth=current_speaker_mouth,
        silence_gap_sec=gap,
        note=(
            f"expected speaker changes ({previous_last_turn.expected_speaker_key} -> "
            f"{current_first_turn.expected_speaker_key}) across the Clip boundary; "
            "evidence reuses R3's per-character mouth-activity authority, never "
            "pyannote cluster identity"
        ),
    )


# ---------------------------------------------------------------------------
# Section 20-21: dimensional bundle + conflict preservation.
# ---------------------------------------------------------------------------

ContinuityObservability = Literal["SUFFICIENT", "LOW_COVERAGE", "INSUFFICIENT_EVIDENCE", "NOT_APPLICABLE"]


class ContinuityConflict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    description: str
    dimension_a: str
    conclusion_a: str
    dimension_b: str
    conclusion_b: str


def detect_continuity_conflicts(
    *,
    identity: IdentityContinuityEvidence | None,
    appearance: VisualAppearanceContinuityEvidence | None,
    motion: MotionContinuityEvidence | None,
    audio_boundary: AudioBoundaryContinuityEvidence | None,
) -> tuple[ContinuityConflict, ...]:
    """Section 21: never forces a verdict -- every example in the spec is
    detected structurally and recorded, not resolved."""
    conflicts: list[ContinuityConflict] = []
    if identity is not None and appearance is not None:
        if identity.overall_state == "IDENTITY_PRESERVED" and appearance.state == "LARGE_APPEARANCE_JUMP_PROXY":
            conflicts.append(ContinuityConflict(
                description="identity matches but low-level scene appearance jumps strongly",
                dimension_a="IDENTITY", conclusion_a="IDENTITY_PRESERVED",
                dimension_b="APPEARANCE", conclusion_b="LARGE_APPEARANCE_JUMP_PROXY",
            ))
        if identity.overall_state in ("CHARACTER_DISAPPEARED", "IDENTITY_MISMATCH") and appearance.state == "STABLE":
            conflicts.append(ContinuityConflict(
                description="character set changed unexpectedly while low-level appearance is stable",
                dimension_a="IDENTITY", conclusion_a=identity.overall_state,
                dimension_b="APPEARANCE", conclusion_b="STABLE",
            ))
    if motion is not None and identity is not None and motion.state == "LARGE_DISCONTINUITY_PROXY" and identity.overall_state == "IDENTITY_PRESERVED":
        conflicts.append(ContinuityConflict(
            description="RAFT/motion-proxy reports large flow but character identity tracks smoothly",
            dimension_a="MOTION", conclusion_a="LARGE_DISCONTINUITY_PROXY",
            dimension_b="IDENTITY", conclusion_b="IDENTITY_PRESERVED",
        ))
    if audio_boundary is not None and identity is not None and audio_boundary.state == "CONSISTENT" and identity.unexpected_new_characters:
        conflicts.append(ContinuityConflict(
            description="audio boundary is consistent but the visible character set changed unexpectedly",
            dimension_a="AUDIO_BOUNDARY", conclusion_a="CONSISTENT",
            dimension_b="IDENTITY", conclusion_b=f"unexpected new characters: {identity.unexpected_new_characters}",
        ))
    return tuple(conflicts)


class TemporalContinuityEvidence(BaseModel):
    """Section 31: the top-level, dimensional (never scalar) evidence
    bundle. No field here is, or feeds directly into, a Candidate
    decision -- Batch M decides what to do with this."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    previous_candidate_id: str | None
    current_candidate_id: str
    workflow_role: str
    scene_transition_mode: str | None
    role_requires_strong_continuity: bool

    tail_window: WindowSpec | None
    head_window: WindowSpec | None

    identity: IdentityContinuityEvidence | None
    spatial: SpatialContinuityEvidence | None
    motion: MotionContinuityEvidence | None
    appearance: VisualAppearanceContinuityEvidence | None
    audio_boundary: AudioBoundaryContinuityEvidence | None
    speaker_boundary: SpeakerBoundaryContinuityEvidence | None

    observability: ContinuityObservability
    conflicts: tuple[ContinuityConflict, ...]
    config: TemporalWindowConfig
    note: str


def build_temporal_continuity_evidence(
    *,
    current_candidate_id: str,
    previous_candidate_id: str | None,
    workflow_role: WorkflowRole,
    scene_transition_mode: SceneTransitionMode | None,
    tail_window: WindowSpec | None = None,
    head_window: WindowSpec | None = None,
    identity: IdentityContinuityEvidence | None = None,
    spatial: SpatialContinuityEvidence | None = None,
    motion: MotionContinuityEvidence | None = None,
    appearance: VisualAppearanceContinuityEvidence | None = None,
    audio_boundary: AudioBoundaryContinuityEvidence | None = None,
    speaker_boundary: SpeakerBoundaryContinuityEvidence | None = None,
    config: TemporalWindowConfig = DEFAULT_CONTINUITY_WINDOW_CONFIG,
) -> TemporalContinuityEvidence:
    """Section 5: role-aware top-level dispatch.

    START (Clip 1, no scene_transition_mode) has NO predecessor visual
    continuity requirement at all -- returns NOT_APPLICABLE across every
    dimension rather than fabricating a PASS or a FAIL (Section 26).
    NEW_SCENE_REESTABLISH does not require CONTINUE-level visual
    continuity (Section 5C) -- ``role_requires_strong_continuity=False``
    is threaded into the appearance classifier by the caller so a
    legitimate reset is labeled ``SCENE_RESET_OBSERVED``, not a defect.
    """
    if workflow_role is WorkflowRole.START and scene_transition_mode is None and previous_candidate_id is None:
        return TemporalContinuityEvidence(
            previous_candidate_id=None, current_candidate_id=current_candidate_id,
            workflow_role=workflow_role.value, scene_transition_mode=None,
            role_requires_strong_continuity=False, tail_window=None, head_window=head_window,
            identity=None, spatial=None, motion=None, appearance=None, audio_boundary=None, speaker_boundary=None,
            observability="NOT_APPLICABLE", conflicts=(), config=config,
            note="Clip 1 START has no predecessor -- continuity is NOT_APPLICABLE, not PASS-by-fabrication",
        )

    requires_strong = scene_transition_mode is not SceneTransitionMode.NEW_SCENE_REESTABLISH

    dimension_states: list[str] = [d.state for d in (spatial, motion, appearance, audio_boundary) if d is not None]
    if identity is not None:
        dimension_states.append(identity.overall_state)
    if not dimension_states:
        observability: ContinuityObservability = "INSUFFICIENT_EVIDENCE"
    elif all(s == "INSUFFICIENT_EVIDENCE" for s in dimension_states):
        observability = "INSUFFICIENT_EVIDENCE"
    elif any(s == "INSUFFICIENT_EVIDENCE" for s in dimension_states):
        observability = "LOW_COVERAGE"
    else:
        observability = "SUFFICIENT"

    conflicts = detect_continuity_conflicts(
        identity=identity, appearance=appearance, motion=motion, audio_boundary=audio_boundary,
    )

    return TemporalContinuityEvidence(
        previous_candidate_id=previous_candidate_id, current_candidate_id=current_candidate_id,
        workflow_role=workflow_role.value,
        scene_transition_mode=scene_transition_mode.value if scene_transition_mode is not None else None,
        role_requires_strong_continuity=requires_strong,
        tail_window=tail_window, head_window=head_window,
        identity=identity, spatial=spatial, motion=motion, appearance=appearance,
        audio_boundary=audio_boundary, speaker_boundary=speaker_boundary,
        observability=observability, conflicts=conflicts, config=config,
        note=(
            "NEW_SCENE_REESTABLISH: CONTINUE-level visual continuity rules do not apply"
            if not requires_strong
            else "CONTINUE: standard cross-clip continuity evidence"
        ),
    )
