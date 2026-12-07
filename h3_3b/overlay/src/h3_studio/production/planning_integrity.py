from __future__ import annotations

import hashlib
import json
from typing import Any

from h3_studio.db.models import Beat, Episode


def planning_snapshot(episode: Episode, beat: Beat) -> dict[str, Any]:
    """Capture only application-owned inputs used to plan a Clip.

    Reference and workflow snapshots belong to Candidate preparation, not to a
    planned Clip. Keeping that boundary explicit prevents a planned Clip from
    claiming that it has already been validated for rendering.
    """
    scene = beat.scene
    act = scene.act
    return {
        "episode": {
            "target_runtime_sec": episode.target_runtime_sec,
            "settings": dict(episode.settings_json or {}),
        },
        "project": {"settings": dict(episode.project.settings_json or {})},
        "act": {
            "id": str(act.id),
            "title": act.title,
            "purpose": act.purpose,
            "target_runtime_sec": act.target_runtime_sec,
            "entry_state": dict(act.entry_state_json or {}),
            "exit_state": dict(act.exit_state_json or {}),
        },
        "scene": {
            "id": str(scene.id),
            "title": scene.title,
            "location": scene.location,
            "purpose": scene.purpose,
            "goal": scene.goal,
            "conflict": scene.conflict,
            "target_runtime_sec": scene.target_runtime_sec,
            "estimated_clip_budget": scene.estimated_clip_budget,
        },
        "beat": {
            "id": str(beat.id),
            "title": beat.title,
            "trigger": beat.trigger,
            "required_events": list(beat.required_events_json or []),
            "emotional_change": dict(beat.emotional_change_json or {}),
            "exit_state": dict(beat.exit_state_json or {}),
            "next_story_pressure": beat.next_story_pressure,
            "clip_budget": [beat.min_clip_budget, beat.target_clip_budget, beat.max_clip_budget],
            "exit_condition": beat.exit_condition,
            "required_event_records": [
                {
                    "event_id": event.event_key,
                    "sequence_number": event.sequence_number,
                    "title": event.title,
                }
                for event in getattr(beat, "events", ())
                if getattr(event, "is_active", True)
            ] or list(beat.required_events_json or []),
        },
    }


def planning_fingerprint(snapshot: dict[str, Any]) -> str:
    encoded = json.dumps(
        snapshot, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def current_planning_fingerprint(episode: Episode, beat: Beat) -> str:
    return planning_fingerprint(planning_snapshot(episode, beat))
