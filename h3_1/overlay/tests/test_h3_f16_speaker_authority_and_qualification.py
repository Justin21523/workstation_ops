"""Tests for F16 speaker authority, visual reference ordering, and qualification invariants."""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import MagicMock

import pytest

from h3_studio.db.models import ReferencePreset, ReferencePresetMember, Speaker
from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.planning.execution_contract import (
    _enforce_speaker_action_consistency,
)
from h3_studio.planning.h3_execution_prompt import (
    build_h3_speaker_token_map,
    project_h3_execution_prompt,
)
from h3_studio.planning.schemas import (
    ClipSpec,
    DialogueTurn,
    SpeakerBinding,
)
from h3_studio.production.director import default_director_plan
from h3_studio.production.reference_authority import production_speaker_bindings


def test_preset_visual_ordering_derived_from_picture_slot_not_uuid() -> None:
    session = MagicMock()
    preset_id = uuid.uuid4()
    preset = ReferencePreset(
        id=preset_id,
        project_id=uuid.uuid4(),
        key="test_preset",
        display_name="Test Preset",
    )

    sub1_id = uuid.UUID("22222222-2222-2222-2222-222222222222")
    sub2_id = uuid.UUID("11111111-1111-1111-1111-111111111111")

    # Speaker B has UUID starting with "0" (lexically earlier)
    spk_b_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    # Speaker A has UUID starting with "9" (lexically later)
    spk_a_id = uuid.UUID("99999999-9999-9999-9999-999999999999")

    spk_a = Speaker(id=spk_a_id, key="s1", entity_id=uuid.uuid4(), subject_id=sub1_id)
    spk_b = Speaker(id=spk_b_id, key="s2", entity_id=uuid.uuid4(), subject_id=sub2_id)

    # But Speaker A is bound to PICTURE slot 1, Speaker B is bound to PICTURE slot 2
    members = [
        ReferencePresetMember(id=uuid.uuid4(), preset_id=preset_id, slot_kind=ReferenceSlotKind.AUDIO, slot_index=1, subject_id=sub1_id, speaker_id=spk_a_id, is_active=True),
        ReferencePresetMember(id=uuid.uuid4(), preset_id=preset_id, slot_kind=ReferenceSlotKind.AUDIO, slot_index=2, subject_id=sub2_id, speaker_id=spk_b_id, is_active=True),
        ReferencePresetMember(id=uuid.uuid4(), preset_id=preset_id, slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, subject_id=sub1_id, speaker_id=None, is_active=True),
        ReferencePresetMember(id=uuid.uuid4(), preset_id=preset_id, slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, subject_id=sub2_id, speaker_id=None, is_active=True),
    ]

    session.scalars.return_value.all.return_value = members
    session.get.side_effect = lambda model, obj_id: {spk_a_id: spk_a, spk_b_id: spk_b}.get(obj_id)

    # Mock validate_reference_preset and resolve_speaker
    with pytest.MonkeyPatch.context() as mp:
        readiness = MagicMock(status="READY", issues=())
        mp.setattr("h3_studio.production.reference_authority.validate_reference_preset", lambda s, p: readiness)

        from h3_studio.production.reference_authority import SpeakerResolution
        def mock_resolve_speaker(s, p, key):
            if key == "s1":
                return SpeakerResolution(
                    speaker_id=spk_a_id,
                    speaker_key="s1",
                    entity_key="character_a",
                    subject_key="sub1",
                    picture_slots=(1,),
                    audio_slot=1,
                    identity_reference_ids=(uuid.uuid4(),),
                    voice_reference_id=uuid.uuid4(),
                    voice_reference_version=1,
                    voice_checksum="hash_a",
                )
            return SpeakerResolution(
                speaker_id=spk_b_id,
                speaker_key="s2",
                entity_key="character_b",
                subject_key="sub2",
                picture_slots=(2,),
                audio_slot=2,
                identity_reference_ids=(uuid.uuid4(),),
                voice_reference_id=uuid.uuid4(),
                voice_reference_version=1,
                voice_checksum="hash_b",
            )

        mp.setattr("h3_studio.production.reference_authority.resolve_speaker", mock_resolve_speaker)

        res = production_speaker_bindings(session, preset)
        # Verify Character A (PICTURE slot 1) is subject_index 1 despite spk_b having earlier UUID
        assert res[0]["character_label"] == "character_a"
        assert res[0]["subject_index"] == 1
        assert res[1]["character_label"] == "character_b"
        assert res[1]["subject_index"] == 2


def test_second_visual_subject_as_first_vocal_speaker() -> None:
    binding1 = SpeakerBinding(
        speaker_key="s1",
        subject_index=1,
        character_label="luca",
        picture_slot_indexes=(1,),
        audio_slot_index=1,
    )
    binding2 = SpeakerBinding(
        speaker_key="s2",
        subject_index=2,
        character_label="alberto",
        picture_slot_indexes=(2,),
        audio_slot_index=2,
    )
    spec = ClipSpec(
        purpose="reaction",
        story_intent="Alberto reacts with a question.",
        style="warm, cinematic",
        continuity="Continues from previous beat.",
        camera="Medium two-shot",
        actions="Alberto looks at Luca with surprise; Luca listens silently.",
        audio="harbor ambience",
        ending_state="Both characters stand quietly with closed mouths.",
        bindings=(binding1, binding2),
        present_subject_keys=("s1", "s2"),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="s2",
                text="A giant cat?",
                language="English",
            ),
        ),
    )
    tokens = build_h3_speaker_token_map(spec)
    assert tokens == {"s2": "(S1)"}

    # Only s2 is active, so only s2 gets an audio tag
    audio_tags = {"s2": "<Audio 1>"}
    result = project_h3_execution_prompt(spec, speaker_audio_tags=audio_tags, speech_requirement="REQUIRED")

    text = result.text
    # Subject 1 (luca) is present but silent
    assert "<Subject 1> is luca from <Picture 1>." in text
    assert "voice-timbre reference for <Subject 1>" not in text

    # Subject 2 (alberto) is visual Subject 2 and local S1
    assert "<Subject 2> is alberto from <Picture 2>. <Audio 1> is the voice-timbre reference for <Subject 2> (S1)." in text
    assert "<Subject 2> (S1) <Audio 1> says: <d>[English] A giant cat?</d>" in text


def test_silent_listener_speech_semantic_sanitization_and_audit() -> None:
    payload: dict[str, Any] = {
        "actions": "Luca launches into a rapid-fire school story. He speaks with genuine excitement.",
        "purpose": "Luca tells the story while Alberto listens.",
        "story_intent": "Luca keeps talking about his school friend.",
        "continuity": "Luca continues walking and talking. Luca is currently speaking (mouth open).",
        "ending_state": "Luca continues walking and talking, his energy high.",
    }
    _enforce_speaker_action_consistency(payload, silent_character_labels=["luca"])

    assert "speaks with genuine excitement" not in payload["actions"]
    assert "gestures with genuine excitement" in payload["actions"]
    assert "launches into" not in payload["actions"]
    assert "walking and talking" not in payload["continuity"]
    assert "mouth open" not in payload["continuity"]
    assert "walking and talking" not in payload["ending_state"]


def test_camera_intent_preservation_dolly_in() -> None:
    director = default_director_plan(
        visual_objective="Show character surprise.",
        continuity="Seamless tracking.",
        camera="Medium two-shot, dolly in on the subjects to emphasize reaction",
    )
    assert director.shot_intent.camera_movement == "DOLLY_IN"
    assert director.shot_intent.movement_target == "the subjects"
    assert director.shot_intent.movement_speed == "MODERATE"
