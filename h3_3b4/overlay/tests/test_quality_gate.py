from __future__ import annotations

import pytest

from h3_studio.planning.quality_gate import (
    ClipQualityGateError,
    assert_clip_quality,
    validate_clip_quality,
)
from h3_studio.planning.schemas import ClipSpec


def _spec(**updates: object) -> ClipSpec:
    data: dict[str, object] = {
        "purpose": "advance",
        "story_intent": "decision",
        "style": "cinematic",
        "continuity": "continue",
        "camera": "medium",
        "actions": "look",
        "audio": "room tone",
        "ending_state": "decided",
        "bindings": [
            {
                "speaker_key": "S1",
                "subject_index": 1,
                "character_label": "A",
                "audio_slot_index": 1,
            }
        ],
    }
    data.update(updates)
    return ClipSpec.model_validate(data)


def test_quality_gate_rejects_runtime_instructions() -> None:
    with pytest.raises(ClipQualityGateError):
        assert_clip_quality(_spec(actions="write class_type node_id workflow JSON"))


def test_quality_gate_reports_dialogue_density_warning() -> None:
    report = validate_clip_quality(
        _spec(
            dialogue_turns=[
                {
                    "order": 1,
                    "speaker_key": "S1",
                    "text": "x" * 400,
                }
            ],
            first_speaker="S1",
            last_speaker="S1",
        )
    )
    assert report.passed
    assert report.risk_scores["dialogue_density"] > 0.85
    assert report.warnings


def test_quality_gate_requires_speaker_boundaries_for_dialogue() -> None:
    with pytest.raises(ClipQualityGateError):
        assert_clip_quality(
            _spec(
                dialogue_turns=[
                    {
                        "order": 1,
                        "speaker_key": "S1",
                        "text": "Hello",
                    }
                ]
            )
        )
