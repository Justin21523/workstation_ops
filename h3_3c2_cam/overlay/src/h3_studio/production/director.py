"""Minimal, backend-validated visual direction contracts."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ShotPurpose = Literal[
    "ESTABLISH_SPACE", "COVERAGE", "REACTION_EMPHASIS", "TIGHTEN_EMOTION",
    "CUTAWAY", "HOLD", "TRANSITION",
]
ShotSize = Literal[
    "EXTREME_WIDE", "WIDE", "MEDIUM_WIDE", "MEDIUM", "MEDIUM_CLOSE",
    "CLOSE", "EXTREME_CLOSE", "UNSPECIFIED",
]
CameraAngle = Literal[
    "EYE_LEVEL", "HIGH_ANGLE", "LOW_ANGLE", "OVER_SHOULDER", "PROFILE",
    "THREE_QUARTER", "TOP_DOWN", "UNSPECIFIED",
]
CameraMovement = Literal[
    "STATIC", "DOLLY_IN", "DOLLY_OUT", "PAN", "TILT", "TRUCK", "ORBIT",
    "HANDHELD_DRIFT", "PULL_FOCUS",
]
MovementSpeed = Literal["STILL", "SLOW", "MODERATE", "FAST"]
TransitionLanguage = Literal[
    "CONTINUOUS", "CUT", "REACTION_CUT", "MATCH_CUT", "DISSOLVE", "AUDIO_CROSSFADE",
]
HorizontalZone = Literal["LEFT", "CENTER", "RIGHT", "UNSPECIFIED"]
DepthZone = Literal["FOREGROUND", "MIDGROUND", "BACKGROUND", "UNSPECIFIED"]


class SceneDirectorPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    visual_objective: str = Field(min_length=1, max_length=500)
    coverage_strategy: str = Field(default="", max_length=500)
    shot_rhythm: str = Field(default="", max_length=300)
    camera_style: str = Field(default="", max_length=400)
    reaction_coverage: str = Field(default="", max_length=400)
    spatial_continuity_guidance: str = Field(default="", max_length=500)
    environment_lighting_continuity: str = Field(default="", max_length=500)
    transition_language: str = Field(default="", max_length=300)
    axis_guidance: str = Field(default="", max_length=300)


class ShotIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    shot_purpose: ShotPurpose
    shot_size: ShotSize = "UNSPECIFIED"
    camera_angle: CameraAngle = "UNSPECIFIED"
    # The model-facing contract asks for concise framing prose, but a real
    # Qwen response can include the complete subject/composition description
    # while still being a single usable shot instruction.  300 characters
    # caused valid production plans to fail before the backend could resolve
    # their camera language.  Keep a bounded ceiling (and compact it at the
    # H3 projection boundary) rather than rejecting the entire plan.
    start_framing: str = Field(min_length=1, max_length=500)
    end_framing: str = Field(min_length=1, max_length=500)
    camera_movement: CameraMovement = "STATIC"
    movement_direction: str = Field(default="", max_length=180)
    movement_speed: MovementSpeed = "STILL"
    movement_target: str = Field(default="", max_length=240)
    subjects_framed: tuple[str, ...] = Field(default=(), max_length=8)
    reaction_or_coverage_purpose: str = Field(default="", max_length=400)
    transition_in: TransitionLanguage = "CONTINUOUS"
    transition_out: TransitionLanguage = "CONTINUOUS"
    continuity_notes: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def movement_has_semantics(self) -> ShotIntent:
        if self.camera_movement != "STATIC":
            if not self.movement_target.strip():
                raise ValueError("DIRECTOR_MOVEMENT_TARGET_REQUIRED")
            if self.movement_speed == "STILL":
                raise ValueError("DIRECTOR_MOVEMENT_SPEED_REQUIRED")
        return self


class SpatialBlockingIntent(BaseModel):
    """Dynamic blocking; subject_index is a reference selector, not identity."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    subject_index: int = Field(ge=1)
    horizontal_zone: HorizontalZone = "UNSPECIFIED"
    depth_zone: DepthZone = "UNSPECIFIED"
    facing_target: str = Field(default="", max_length=180)
    gaze_target: str = Field(default="", max_length=180)
    posture: str = Field(default="", max_length=240)
    motion_action: str = Field(default="", max_length=400)
    held_props: tuple[str, ...] = Field(default=(), max_length=8)
    interaction_target: str = Field(default="", max_length=180)
    entry_exit_state: str = Field(default="", max_length=180)


class SpatialBeatIntent(BaseModel):
    """One authored dynamic blocking change owned by a stable character key."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    beat_id: str = Field(min_length=1, max_length=80)
    character_key: str = Field(min_length=1, max_length=120)
    # No existing BeatExecutionSchedule field orders dialogue and spatial
    # events together, so this is the minimal shared playback-order key.
    # Dialogue turn n occupies n*100; spatial events use the open intervals.
    timeline_order: int = Field(ge=2)
    blocking: SpatialBlockingIntent


class DirectorProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    scene_director_plan: SceneDirectorPlan
    shot_intent: ShotIntent
    spatial_blocking: tuple[SpatialBlockingIntent, ...] = Field(default=(), max_length=8)


def default_director_plan(*, visual_objective: str, continuity: str, camera: str) -> DirectorProposal:
    objective = visual_objective.strip() or "Stage the current story action clearly."
    camera_text = camera.strip() or "a stable camera"
    cam_lower = camera_text.lower().replace("_", " ").replace("-", " ")

    movement: CameraMovement = "STATIC"
    target = ""
    speed: MovementSpeed = "STILL"
    if any(p in cam_lower for p in ("dolly in", "push in", "pushes in", "zoom in")):
        movement = "DOLLY_IN"
        target = "the subjects"
        speed = "MODERATE"
    elif any(p in cam_lower for p in ("dolly out", "pull out", "pulls out", "zoom out")):
        movement = "DOLLY_OUT"
        target = "the scene"
        speed = "MODERATE"
    elif "pan" in cam_lower:
        movement = "PAN"
        target = "the subjects"
        speed = "MODERATE"
    elif "tilt" in cam_lower:
        movement = "TILT"
        target = "the subjects"
        speed = "MODERATE"
    elif "truck" in cam_lower or "tracking" in cam_lower:
        movement = "TRUCK"
        target = "the moving subjects"
        speed = "MODERATE"
    elif "orbit" in cam_lower or "arc" in cam_lower:
        movement = "ORBIT"
        target = "the subjects"
        speed = "MODERATE"
    elif "handheld" in cam_lower or "drift" in cam_lower:
        movement = "HANDHELD_DRIFT"
        target = "the subjects"
        speed = "SLOW"
    elif "pull focus" in cam_lower or "rack focus" in cam_lower:
        movement = "PULL_FOCUS"
        target = "the subjects"
        speed = "SLOW"

    return DirectorProposal(
        scene_director_plan=SceneDirectorPlan(
            visual_objective=objective,
            coverage_strategy="Keep the current story action readable in one deliberate composition.",
            camera_style=camera_text,
            spatial_continuity_guidance=continuity.strip(),
            transition_language="Preserve the authorized transition into and out of this Clip.",
        ),
        shot_intent=ShotIntent(
            shot_purpose="COVERAGE",
            start_framing=camera_text,
            end_framing=camera_text,
            camera_movement=movement,
            movement_target=target,
            movement_speed=speed,
            continuity_notes=continuity.strip(),
        ),
    )



# LF2-R4T-F15-G-P2.1: MiniMax H3's official camera-motion vocabulary
# (base-en.txt SS4.3) is a closed list -- Zoom In/Out, Push In/Pull Out, Pan
# Left/Right, Truck Left/Right, Tilt Up/Down, Pedestal Up/Down, Arc Shot,
# Tracking Shot, Static Shot, Shake Slightly/Strongly, POV, Roll CW/CCW --
# composed as natural English (motion + optional amplitude + optional
# speed), not a strict lexical whitelist a submitted prompt must match
# exactly. This map is normalization GUIDANCE: prefer the official verb
# when our internal CameraMovement has a real official equivalent; two
# internal values (HANDHELD_DRIFT, PULL_FOCUS) have no faithful official
# equivalent (a slow handheld float is not literal camera "shake," and
# focus-racking is not a camera-motion type in the official taxonomy at
# all) and are intentionally left as our own descriptive extension rather
# than forced into a mismatched official term.
_OFFICIAL_CAMERA_MOTION_VERBS: dict[str, str] = {
    "DOLLY_IN": "pushes in",
    "DOLLY_OUT": "pulls out",
    "PAN": "pans",
    "TILT": "tilts",
    "TRUCK": "trucks",
    "ORBIT": "arcs",
}


def director_prose(
    shot: ShotIntent,
    *,
    blocking: Iterable[SpatialBlockingIntent] = (),
    scene_plan: SceneDirectorPlan | None = None,
) -> str:
    if shot.camera_movement == "STATIC":
        # Official base-en.txt example: "The camera holds a static shot as
        # the runner exits the frame." -- name the official term explicitly
        # rather than only describing its effect.
        movement = f"The camera holds a static shot, ending in {shot.end_framing.rstrip('.')}."
    else:
        direction = f" {shot.movement_direction}" if shot.movement_direction else ""
        verb = _OFFICIAL_CAMERA_MOTION_VERBS.get(
            shot.camera_movement, shot.camera_movement.replace("_", " ").lower()
        )
        speed = (
            f" at {shot.movement_speed.lower()} speed"
            if shot.movement_speed not in ("STILL", "MODERATE")
            else ""
        )
        movement = (
            f"The camera {verb}{speed}{direction} toward {shot.movement_target}, "
            f"ending in {shot.end_framing.rstrip('.')}."
        )
    subjects = ""
    if shot.subjects_framed:
        subjects = " Keep these subjects readable: " + ", ".join(shot.subjects_framed) + "."
    blocking_lines = []
    for item in blocking:
        # LF2-R4T-F15-G: unknown structured spatial values are backend
        # evidence, not video instruction -- omit them from the model-facing
        # prose entirely rather than emitting a literal "an unspecified
        # horizontal/depth zone" placeholder phrase.
        details = [f"Subject {item.subject_index}"]
        if item.horizontal_zone != "UNSPECIFIED":
            details.append(item.horizontal_zone.lower())
        if item.depth_zone != "UNSPECIFIED":
            details.append(item.depth_zone.lower())
        if item.facing_target:
            details.append(f"facing {item.facing_target}")
        if item.gaze_target:
            details.append(f"gazing toward {item.gaze_target}")
        if item.posture:
            details.append(item.posture)
        if item.motion_action:
            details.append(item.motion_action)
        blocking_lines.append("; ".join(details))
    blocking_text = " Blocking: " + " | ".join(blocking_lines) + "." if blocking_lines else ""
    # Resolve both boundaries into one sentence.  The previous projection
    # emitted an unconditional "seamless" sentence followed by a second
    # sentence for each boundary, so a CUT could reach H3 alongside a
    # contradictory continuous-shot instruction.  The two boundaries are
    # still represented independently in ShotIntent; only their natural
    # language projection is consolidated here.
    #
    # LF2-R4T-F15-G-P2.1 conformance note: base-en.txt SS4.2's official cut
    # verbs ("the camera/shot cuts to"/"transitions to"/"changes to"/
    # "switches to") describe a same-video shot-to-shot cut with a visible
    # destination inside ONE prompt's [Shot N] sequence. This production
    # renders exactly one [Shot 1] per Clip -- "transition_in"/
    # "transition_out" describe whether THIS Clip's own single shot is
    # authorized to begin/end on a hard cut relative to the NEIGHBORING
    # Clip (a separate render), not an internal cut within this video.
    # That is a real, deliberate difference in what is being described, not
    # a missed official term -- documented here as
    # OUR_PRODUCTION_EXTENSION (cross-Clip boundary authorization
    # language) per docs/H3_OFFICIAL_REF2VA_PROMPT_CONTRACT.md, rather than
    # mechanically substituting an official verb that would misdescribe a
    # same-video event that doesn't occur here.
    transition_labels = {
        "CONTINUOUS": "continuous continuation",
        "CUT": "deliberate cut",
        "REACTION_CUT": "deliberate reaction cut",
        "MATCH_CUT": "motivated match cut",
        "DISSOLVE": "dissolve",
        "AUDIO_CROSSFADE": "audio crossfade",
    }
    incoming = transition_labels[shot.transition_in]
    outgoing = transition_labels[shot.transition_out]
    if shot.transition_in == shot.transition_out == "CONTINUOUS":
        transition_text = " Keep this shot continuous through both boundaries."
    elif shot.transition_in == shot.transition_out:
        transition_text = f" Use an authorized {incoming} at the shot boundary."
    else:
        transition_text = (
            f" Enter through the authorized {incoming}; leave through the authorized {outgoing}."
        )
    purpose = shot.shot_purpose.replace("_", " ").lower()
    scene_text = ""
    if scene_plan is not None:
        scene_transition = scene_plan.transition_language.strip()
        transition_words = scene_transition.casefold()
        has_cut = any(value in transition_words for value in ("cut", "dissolve", "crossfade"))
        has_continuity = any(value in transition_words for value in ("seamless", "continuous"))
        resolved_transition = (
            scene_transition
            if not (has_cut and shot.transition_in == shot.transition_out == "CONTINUOUS")
            and not (has_continuity and any(
                value != "CONTINUOUS" for value in (shot.transition_in, shot.transition_out)
            ))
            else ""
        )
        scene_parts = [
            scene_plan.visual_objective,
            scene_plan.coverage_strategy,
            scene_plan.shot_rhythm,
            scene_plan.camera_style,
            scene_plan.reaction_coverage,
            scene_plan.spatial_continuity_guidance,
            scene_plan.environment_lighting_continuity,
            resolved_transition,
            scene_plan.axis_guidance,
        ]
        selected = "; ".join(item.strip() for item in scene_parts if item.strip())
        if selected:
            scene_text = f" Director guidance: {selected}."
    return f"Shot purpose: {purpose}. Begin in {shot.start_framing.rstrip('.')}. {movement}{subjects}{blocking_text}{transition_text}{scene_text}".strip()


_V2_GENERIC_SHOT_PURPOSES = frozenset({"COVERAGE", "HOLD", "TRANSITION"})
_V2_DEFAULT_COVERAGE_STRATEGY = "Keep the current story action readable in one deliberate composition."
_V2_DEFAULT_TRANSITION_GUIDANCE = "Preserve the authorized transition into and out of this Clip."


def director_prose_v2(
    shot: ShotIntent,
    *,
    blocking: Iterable[SpatialBlockingIntent] = (),
    scene_plan: SceneDirectorPlan | None = None,
) -> str:
    """V2 content policy: one semantic owner per camera/framing concept.

    Unlike ``director_prose`` (V1, kept byte-for-byte unchanged for
    historical replay), this never lets multiple independently-authored
    fields assert the same idea -- e.g. ``shot.subjects_framed``'s
    "Keep these subjects readable" clause and
    ``scene_plan.coverage_strategy``'s near-duplicate default both
    asserting readability -- and never emits a bare single-word
    ``shot_purpose`` (e.g. "coverage.") as its own orphan sentence
    fragment. Both were confirmed root causes of the natural-language
    corruption observed in the R1 V2 render: ``director_prose`` + V2's
    former label-stripping regex (``_v2_camera_line``) only removed the
    ``"Shot purpose:"``/``"Director guidance:"`` LABELS after the fact,
    leaving the underlying duplicated/orphaned content behind. This
    function resolves ownership directly from typed authority instead
    -- nothing is serialized and then regex-scrubbed.
    """
    opening = shot.start_framing.rstrip(".")
    if shot.shot_purpose in _V2_GENERIC_SHOT_PURPOSES:
        # A generic purpose (COVERAGE/HOLD/TRANSITION) adds no information
        # beyond the framing text itself -- folding it in would either be
        # a no-op or (for a single-word enum) an orphan fragment.
        clauses = [f"Begin in {opening}."]
    else:
        purpose_phrase = shot.shot_purpose.replace("_", " ").lower()
        clauses = [f"Begin in {opening}, as {purpose_phrase}."]

    if shot.camera_movement == "STATIC":
        clauses.append(
            f"The camera holds a static shot, ending in {shot.end_framing.rstrip('.')}."
        )
    else:
        direction = f" {shot.movement_direction}" if shot.movement_direction else ""
        verb = _OFFICIAL_CAMERA_MOTION_VERBS.get(
            shot.camera_movement, shot.camera_movement.replace("_", " ").lower()
        )
        speed = (
            f" at {shot.movement_speed.lower()} speed"
            if shot.movement_speed not in ("STILL", "MODERATE")
            else ""
        )
        clauses.append(
            f"The camera {verb}{speed}{direction} toward {shot.movement_target}, "
            f"ending in {shot.end_framing.rstrip('.')}."
        )

    # Single owner for "subjects must remain visible/readable": the
    # shot-level field, when authored, owns this concept exclusively.
    subjects_owned_by_shot = bool(shot.subjects_framed)
    if subjects_owned_by_shot:
        clauses.append(
            "Keep these subjects readable: " + ", ".join(shot.subjects_framed) + "."
        )

    blocking_lines = []
    for item in blocking:
        details = [f"Subject {item.subject_index}"]
        if item.horizontal_zone != "UNSPECIFIED":
            details.append(item.horizontal_zone.lower())
        if item.depth_zone != "UNSPECIFIED":
            details.append(item.depth_zone.lower())
        if item.facing_target:
            details.append(f"facing {item.facing_target}")
        if item.gaze_target:
            details.append(f"gazing toward {item.gaze_target}")
        if item.posture:
            details.append(item.posture)
        if item.motion_action:
            details.append(item.motion_action)
        blocking_lines.append("; ".join(details))
    if blocking_lines:
        clauses.append("Blocking: " + " | ".join(blocking_lines) + ".")

    transition_labels = {
        "CONTINUOUS": "continuous continuation",
        "CUT": "deliberate cut",
        "REACTION_CUT": "deliberate reaction cut",
        "MATCH_CUT": "motivated match cut",
        "DISSOLVE": "dissolve",
        "AUDIO_CROSSFADE": "audio crossfade",
    }
    incoming = transition_labels[shot.transition_in]
    outgoing = transition_labels[shot.transition_out]
    if shot.transition_in == shot.transition_out == "CONTINUOUS":
        clauses.append("Keep this shot continuous through both boundaries.")
    elif shot.transition_in == shot.transition_out:
        clauses.append(f"Use an authorized {incoming} at the shot boundary.")
    else:
        clauses.append(
            f"Enter through the authorized {incoming}; leave through the authorized {outgoing}."
        )

    if scene_plan is not None:
        scene_transition = scene_plan.transition_language.strip()
        transition_words = scene_transition.casefold()
        has_cut = any(value in transition_words for value in ("cut", "dissolve", "crossfade"))
        has_continuity = any(value in transition_words for value in ("seamless", "continuous"))
        resolved_transition = (
            scene_transition
            if scene_transition != _V2_DEFAULT_TRANSITION_GUIDANCE
            and not (has_cut and shot.transition_in == shot.transition_out == "CONTINUOUS")
            and not (has_continuity and any(
                value != "CONTINUOUS" for value in (shot.transition_in, shot.transition_out)
            ))
            else ""
        )
        # Single owner for "readable action/composition": the opening/
        # ending framing clauses above (always present) already own this
        # concept -- SceneDirectorPlan.coverage_strategy's own default
        # value conveys no information beyond them, so it is excluded
        # unconditionally whenever it is still exactly that unmodified
        # default (not merely when subjects_framed happens to be
        # populated -- a real fixture with empty subjects_framed still
        # exhibited this exact duplication).
        coverage_strategy = scene_plan.coverage_strategy.strip()
        if coverage_strategy == _V2_DEFAULT_COVERAGE_STRATEGY:
            coverage_strategy = ""
        scene_parts = [
            scene_plan.visual_objective,
            coverage_strategy,
            scene_plan.shot_rhythm,
            scene_plan.camera_style,
            scene_plan.reaction_coverage,
            scene_plan.spatial_continuity_guidance,
            scene_plan.environment_lighting_continuity,
            resolved_transition,
            scene_plan.axis_guidance,
        ]
        # Defense-in-depth only (not the primary fix): drop any remaining
        # clause whose normalized text is already fully contained in what
        # has been assembled so far -- substring containment, not exact
        # match, because a free-text field (e.g. camera_style) may repeat
        # the exact framing phrase already embedded inside a longer
        # "Begin in .../ending in ..." sentence above (confirmed in a real
        # R1 fixture: camera_style was byte-identical to start_framing/
        # end_framing). This catches accidental repeats in genuinely
        # free-text fields; it is not what makes single ownership correct
        # in the first place -- that's the exclusions above.
        assembled_casefold = " ".join(clauses).casefold()
        selected_parts: list[str] = []
        for part in scene_parts:
            part = part.strip()
            key = part.casefold().rstrip(".")
            if not part or (key and key in assembled_casefold):
                continue
            selected_parts.append(part)
            assembled_casefold = f"{assembled_casefold} {key}"
        if selected_parts:
            clauses.append("Director guidance: " + "; ".join(selected_parts) + ".")

    return " ".join(clauses).strip()


def assess_shot_continuity(
    previous: Mapping[str, object] | None,
    current: ShotIntent,
    *,
    recent_shots: Iterable[Mapping[str, object]] = (),
) -> tuple[str, ...]:
    if not previous:
        return ()
    warnings: list[str] = []
    previous_size = str(previous.get("shot_size") or "")
    previous_angle = str(previous.get("camera_angle") or "")
    previous_movement = str(previous.get("camera_movement") or "")
    if previous_size == current.shot_size and previous_angle == current.camera_angle:
        warnings.append("DIRECTOR_REPEATED_FRAMING_REVIEW")
    if previous_angle and previous_angle != current.camera_angle and current.transition_in == "CONTINUOUS":
        warnings.append("DIRECTOR_ORIENTATION_CHANGE_WITHOUT_TRANSITION")
    if (
        previous_movement
        and previous_movement != current.camera_movement
        and current.transition_in == "CONTINUOUS"
        and current.camera_movement != "STATIC"
    ):
        warnings.append("DIRECTOR_CAMERA_MOTION_RESET_REVIEW")
    prior_values = [
        (str(item.get("shot_size") or ""), str(item.get("camera_angle") or ""))
        for item in recent_shots
    ]
    if len(prior_values) >= 2 and prior_values[-2:] == [(current.shot_size, current.camera_angle)] * 2:
        warnings.append("DIRECTOR_SHOT_REPETITION_REVIEW")
    return tuple(dict.fromkeys(warnings))


def assess_spatial_continuity(
    previous_ending: Mapping[str, object] | None,
    current_blocking: Iterable[SpatialBlockingIntent],
) -> tuple[str, ...]:
    """Compare planned blocking with observed ending evidence.

    ``previous_ending`` is canonical only when supplied by the approval path;
    this function emits review warnings for unexplained changes and never
    converts a plan into physical truth. Subject indexes are routing selectors
    for one Clip, not character identity and may legitimately cross.
    """
    if not previous_ending:
        return ()
    raw_states = previous_ending.get("character_states")
    if not isinstance(raw_states, Mapping):
        return ()
    prior_by_index: dict[int, Mapping[str, object]] = {}
    for state in raw_states.values():
        if isinstance(state, Mapping) and isinstance(state.get("subject_index"), int):
            prior_by_index[int(state["subject_index"])] = state
    warnings: list[str] = []
    for item in current_blocking:
        previous = prior_by_index.get(item.subject_index)
        if previous is None:
            continue
        prior_zone = str(previous.get("horizontal_zone") or "")
        prior_depth = str(previous.get("depth_zone") or "")
        changed = (
            prior_zone and item.horizontal_zone != "UNSPECIFIED" and prior_zone != item.horizontal_zone
        ) or (
            prior_depth and item.depth_zone != "UNSPECIFIED" and prior_depth != item.depth_zone
        )
        if changed and not item.motion_action.strip() and item.entry_exit_state.upper() not in {"CROSSING", "ENTERING"}:
            warnings.append(f"DIRECTOR_UNMOTIVATED_SPATIAL_CHANGE_REVIEW: subject_index={item.subject_index}")
    return tuple(dict.fromkeys(warnings))


def validate_blocking_subjects(
    blocking: Iterable[SpatialBlockingIntent], *, known_subject_indexes: Iterable[int]
) -> tuple[str, ...]:
    known = set(known_subject_indexes)
    seen: set[int] = set()
    errors: list[str] = []
    for item in blocking:
        if item.subject_index not in known:
            errors.append(f"DIRECTOR_UNKNOWN_SUBJECT_INDEX:{item.subject_index}")
        if item.subject_index in seen:
            errors.append(f"DIRECTOR_DUPLICATE_BLOCKING_SUBJECT:{item.subject_index}")
        seen.add(item.subject_index)
    return tuple(errors)


# PR-1: neither director_prose (V1, byte-for-byte frozen for historical
# replay) nor director_prose_v2 ever projects shot_size/camera_angle into
# model-facing prose -- only the free-text start_framing/end_framing carry
# framing language, so two ClipSpecs differing only in these two typed
# enums (with identical free-text framing) produced an identical final H3
# prompt. This is the single deterministic owner of that projection,
# applied once by the caller (resolve_execution_intent) after either
# frozen prose function returns -- neither prose function's own output is
# modified, preserving V1's replay guarantee and V2's single-ownership
# design.
_SHOT_SIZE_LABELS: dict[str, str] = {
    "EXTREME_WIDE": "an extreme wide shot",
    "WIDE": "a wide shot",
    "MEDIUM_WIDE": "a medium wide shot",
    "MEDIUM": "a medium shot",
    "MEDIUM_CLOSE": "a medium close shot",
    "CLOSE": "a close shot",
    "EXTREME_CLOSE": "an extreme close shot",
}
_CAMERA_ANGLE_LABELS: dict[str, str] = {
    "EYE_LEVEL": "eye level",
    "HIGH_ANGLE": "a high angle",
    "LOW_ANGLE": "a low angle",
    "OVER_SHOULDER": "an over-the-shoulder angle",
    "PROFILE": "a profile angle",
    "THREE_QUARTER": "a three-quarter angle",
    "TOP_DOWN": "a top-down angle",
}


def shot_framing_authority_clause(shot: ShotIntent) -> str:
    """Deterministic ``shot_size``/``camera_angle`` projection, UNSPECIFIED omitted."""
    parts = []
    size_label = _SHOT_SIZE_LABELS.get(shot.shot_size)
    if size_label:
        parts.append(f"Shot size: {size_label}.")
    angle_label = _CAMERA_ANGLE_LABELS.get(shot.camera_angle)
    if angle_label:
        parts.append(f"Camera angle: {angle_label}.")
    return " ".join(parts)


__all__ = [
    "DirectorProposal", "SceneDirectorPlan", "ShotIntent", "SpatialBlockingIntent",
    "assess_shot_continuity", "assess_spatial_continuity", "default_director_plan", "director_prose",
    "director_prose_v2", "shot_framing_authority_clause", "validate_blocking_subjects",
]
