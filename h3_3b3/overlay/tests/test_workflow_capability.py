import pytest
from pydantic import ValidationError

from h3_studio.domain.workflow import WorkflowCapability, validate_workflow_capabilities


def test_h3_capabilities_are_data_not_hardcoded_subjects() -> None:
    capability = validate_workflow_capabilities(
        {
            "picture_slots": 9,
            "video_slots": 3,
            "audio_slots": 3,
            "paired_video_audio_slots": 3,
            "supports_start": True,
            "supports_continue": True,
            "supports_motion_context": True,
            "required_models": ["h3-ref2va", "video-vae", "audio-vae"],
        }
    )

    assert capability.picture_slots == 9
    assert capability.supports_motion_context is True


def test_unknown_capability_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        WorkflowCapability.model_validate({"character_limit": 2})
