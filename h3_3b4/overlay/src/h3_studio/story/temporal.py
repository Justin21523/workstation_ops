"""Deterministic same-scene environment continuity checks."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from h3_studio.domain.enums import SceneTransitionMode, TransitionAuthorityProvenance


@dataclass(frozen=True, slots=True)
class ResolvedSceneTransition:
    mode: SceneTransitionMode
    provenance: TransitionAuthorityProvenance

    def __iter__(self) -> Iterator[Any]:
        yield self.mode
        yield self.provenance


def validate_scene_transition_payload(value: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize a scene transition payload for persistence.

    Empty dict {} or None represents intentionally unspecified transition,
    where legacy fallback is permitted.
    If execution_transition is specified, it must be a valid SceneTransitionMode.
    """
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("transition must be a dictionary")
    if not value:
        return {}
    if "execution_transition" in value:
        raw = value["execution_transition"]
        if raw is None:
            raise ValueError("execution_transition must be a valid SceneTransitionMode, not None")
        try:
            mode = SceneTransitionMode(str(raw))
            return {**value, "execution_transition": mode.value}
        except (ValueError, KeyError) as exc:
            raise ValueError(f"invalid SceneTransitionMode: {raw}") from exc
    return dict(value)


@dataclass(frozen=True, slots=True)
class EnvironmentContinuityState:
    location: str | None = None
    sub_location: str | None = None
    time_of_day: str | None = None
    lighting_phase: str | None = None
    weather: str | None = None
    props: tuple[str, ...] = ()

    @classmethod
    def from_mapping(cls, value: object) -> EnvironmentContinuityState:
        data = value if isinstance(value, dict) else {}
        props = data.get("important_props", data.get("props", ()))
        loc_raw = data.get("location")
        location = str(loc_raw).strip() if loc_raw is not None and str(loc_raw).strip() else None
        return cls(
            location=location,
            sub_location=str(data["sub_location"]) if data.get("sub_location") else None,
            time_of_day=str(data["time_of_day"]) if data.get("time_of_day") else None,
            lighting_phase=str(data["lighting_phase"]) if data.get("lighting_phase") else None,
            weather=str(data["weather"]) if data.get("weather") else None,
            props=tuple(str(item) for item in props) if isinstance(props, (list, tuple)) else (),
        )


def resolve_scene_transition_authority_with_provenance(
    current: dict[str, Any],
    previous_ending: dict[str, Any] | None,
    *,
    explicit_transition: object = None,
    current_scene_id: object = None,
    previous_scene_id: object = None,
) -> ResolvedSceneTransition:
    """Resolve execution transition mode and provenance from StoryPacket state.

    Precedence:
    1. explicit_transition > legacy location fallback.
    2. Contradiction policy: If previous_scene_id and current_scene_id are both
       known and differ, explicit SAME_SCENE_CONTINUATION or SAME_SCENE_NEW_SHOT
       fails closed with ValueError("SCENE_TRANSITION_AUTHORITY_CONFLICT").
    3. Invalid explicit_transition fails closed with ValueError("SCENE_TRANSITION_AUTHORITY_INVALID").
    4. If explicit_transition is None/unspecified, fallback to location heuristic:
       differing locations -> NEW_SCENE_REESTABLISH; same/missing location -> SAME_SCENE_CONTINUATION.
    """
    cur_scene_id = (
        str(current_scene_id).strip()
        if current_scene_id is not None and str(current_scene_id).strip()
        else (
            str(current.get("scene_id")).strip()
            if current.get("scene_id") and str(current.get("scene_id")).strip()
            else None
        )
    )
    prev_raw = dict(previous_ending or {})
    prev_scene_id = (
        str(previous_scene_id).strip()
        if previous_scene_id is not None and str(previous_scene_id).strip()
        else (
            str(prev_raw.get("scene_id")).strip()
            if prev_raw.get("scene_id") and str(prev_raw.get("scene_id")).strip()
            else (
                str(prev_raw.get("clip_scene_id")).strip()
                if prev_raw.get("clip_scene_id") and str(prev_raw.get("clip_scene_id")).strip()
                else None
            )
        )
    )

    if explicit_transition is not None:
        try:
            mode = SceneTransitionMode(str(explicit_transition))
        except (ValueError, KeyError) as exc:
            raise ValueError("SCENE_TRANSITION_AUTHORITY_INVALID") from exc

        # Contradiction check:
        # If both scene IDs are known and differ:
        # SAME_SCENE_CONTINUATION and SAME_SCENE_NEW_SHOT cannot cross scene boundaries.
        if (
            prev_scene_id is not None
            and cur_scene_id is not None
            and prev_scene_id != cur_scene_id
            and mode in (SceneTransitionMode.SAME_SCENE_CONTINUATION, SceneTransitionMode.SAME_SCENE_NEW_SHOT)
        ):
            raise ValueError("SCENE_TRANSITION_AUTHORITY_CONFLICT")

        return ResolvedSceneTransition(
            mode=mode,
            provenance=TransitionAuthorityProvenance.EXPLICIT_STORY,
        )

    # Legacy location fallback only when explicit transition is unspecified
    environment = prev_raw.get("environment_state")
    if isinstance(environment, dict):
        prev_raw = {**prev_raw, **environment}
    previous = EnvironmentContinuityState.from_mapping(prev_raw)
    proposed = EnvironmentContinuityState.from_mapping(current)

    def _normalize_location(loc: str | None) -> str | None:
        if loc is None:
            return None
        cleaned = loc.strip().casefold()
        return cleaned if cleaned else None

    prev_loc = _normalize_location(previous.location)
    prop_loc = _normalize_location(proposed.location)

    if prev_loc is not None and prop_loc is not None and prev_loc != prop_loc:
        fallback_mode = SceneTransitionMode.NEW_SCENE_REESTABLISH
    else:
        fallback_mode = SceneTransitionMode.SAME_SCENE_CONTINUATION

    return ResolvedSceneTransition(
        mode=fallback_mode,
        provenance=TransitionAuthorityProvenance.LEGACY_LOCATION_FALLBACK,
    )


def resolve_scene_transition_authority(
    current: dict[str, Any],
    previous_ending: dict[str, Any] | None,
    *,
    explicit_transition: object = None,
    current_scene_id: object = None,
    previous_scene_id: object = None,
) -> SceneTransitionMode:
    """Resolve one execution transition from StoryPacket state only.

    This is deliberately a story/production projection, not a workflow or
    prompt-language heuristic.  A previous ending may keep environment under
    ``environment_state``; preserve that historical shape without promoting
    it to identity authority.
    """
    return resolve_scene_transition_authority_with_provenance(
        current,
        previous_ending,
        explicit_transition=explicit_transition,
        current_scene_id=current_scene_id,
        previous_scene_id=previous_scene_id,
    ).mode


def project_current_temporal_authority(
    scene: Any | None,
    beat: Any | None,
    episode_style: str | None = None,
) -> dict[str, Any]:
    """Project current scene/beat state without promoting future arc text."""
    scene_entry = getattr(scene, "entry_state_json", {}) if scene is not None else {}
    beat_entry = getattr(beat, "entry_state_json", {}) if beat is not None else {}
    scene_values = [
        *(str(getattr(scene, name, "") or "") for name in ("entry_transition", "location", "visual_style")),
        *(
            (str(value or "") for value in scene_entry.values())
            if isinstance(scene_entry, dict)
            else ()
        ),
    ]
    beat_values = [
        *(str(getattr(beat, name, "") or "") for name in ("visual_intent", "exit_condition")),
        *(
            (str(value or "") for value in beat_entry.values())
            if isinstance(beat_entry, dict)
            else ()
        ),
    ]
    scene_text = " ".join(scene_values)
    beat_text = " ".join(beat_values)
    # Story authors commonly write ``golden-hour``; normalize punctuation so
    # the deterministic authority projection does not lose that state.
    text = f"{scene_text} {beat_text}".casefold().replace("-", " ")
    phase = ""
    for candidate in (
        "late golden hour",
        "golden hour",
        "late afternoon",
        "afternoon",
        "twilight",
        "night",
    ):
        if candidate in text:
            phase = candidate
            break
    location = getattr(scene, "location", None) if scene is not None else None
    return {
        "time_of_day": phase or None,
        "lighting_phase": phase or None,
        "location": str(location) if location else None,
        "sub_location": (
            str((scene_entry or {}).get("sub_location"))
            if isinstance(scene_entry, dict) and scene_entry.get("sub_location")
            else None
        ),
        "scene_continuity_mode": "SAME_SCENE" if scene is not None else None,
        "scene_id": str(scene.id) if scene is not None and getattr(scene, "id", None) else None,
        "weather": None,
        "source": "SCENE_BEAT_AUTHORITY",
        "future_arc_excluded_from_current_prompt": True,
        # Keep provenance without copying the episode-scale lighting arc into
        # the current-state contract consumed by the planner.
        "episode_style_hash": hashlib.sha256((episode_style or "").encode()).hexdigest(),
    }


def future_lighting_arc(episode_style: str | None) -> dict[str, Any]:
    """Keep episode-scale lighting guidance explicitly advisory."""
    return {
        "text": episode_style or "",
        "status": "ADVISORY_NOT_CURRENT",
        "allowed_only_when_authored_transition": True,
    }


def validate_same_scene_continuity(
    previous: EnvironmentContinuityState,
    proposed_text: str,
    *,
    transition_authorized: bool = False,
) -> list[str]:
    """Reject explicit environmental jumps unless story authority allows one."""
    if transition_authorized:
        return []
    text = proposed_text.casefold()
    errors: list[str] = []
    pairs = (
        ("time_of_day", previous.time_of_day, "TEMPORAL_CONTINUITY_BREAK"),
        ("lighting_phase", previous.lighting_phase, "TEMPORAL_CONTINUITY_BREAK"),
        ("location", previous.location, "LOCATION_CONTINUITY_BREAK"),
        ("weather", previous.weather, "WEATHER_CONTINUITY_BREAK"),
    )
    opposites = {
        "night": ("day", "morning", "afternoon", "sunset", "golden"),
        "day": ("night", "midnight", "moonlit", "starlit"),
        "afternoon": ("night", "midnight", "moonlit", "starlit"),
        "golden hour": ("midnight", "night", "moonlit"),
        "sunset": ("morning", "midnight", "night"),
    }
    for field, value, code in pairs:
        if not value:
            continue
        old = value.casefold()
        if field in {"time_of_day", "lighting_phase"}:
            if any(token in text for token in opposites.get(old, ())):
                errors.append(f"{code}: proposed {field} conflicts with approved {value}")
        elif old not in text and field == "location" and any(token in text for token in ("teleport", "new location", "different location")):
            errors.append(f"{code}: proposed location resets approved {value}")
    return errors
