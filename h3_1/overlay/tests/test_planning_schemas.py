from __future__ import annotations

import pytest
from pydantic import ValidationError

from h3_studio.planning.prompt_master import PromptMaster
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding


def _binding(key: str, subject: int, picture: int, audio: int, label: str) -> SpeakerBinding:
    return SpeakerBinding(
        speaker_key=key,
        subject_index=subject,
        character_label=label,
        picture_slot_indexes=(picture,),
        audio_slot_index=audio,
    )


def _spec() -> ClipSpec:
    return ClipSpec(
        purpose="advance the beat",
        story_intent="The pair reaches a decision.",
        style="warm stylized animation",
        continuity="Continue from the approved ending.",
        camera="medium two shot",
        actions="They exchange a look.",
        audio="clean dialogue and quiet ambience",
        ending_state="They leave with a clear decision.",
        bindings=(
            _binding("S-A", 1, 1, 1, "Nova"),
            _binding("S-B", 2, 2, 2, "Milo"),
        ),
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="S-A", text="We go now."),
            DialogueTurn(order=2, speaker_key="S-B", text="Agreed."),
        ),
        first_speaker="S-A",
        last_speaker="S-B",
    )


def test_story_packet_is_generic_and_data_only() -> None:
    packet = StoryPacket(
        episode_title="Episode",
        act_title="Act",
        scene_title="Scene",
        beat_title="Beat",
        goal="Reach the gate",
        conflict="The gate is locked",
        required_change="They find a key",
    )

    assert packet.entry_state == {}
    assert packet.required_change == "They find a key"


def test_prompt_master_is_deterministic_and_enforces_speaker_lock() -> None:
    prompt = PromptMaster().format(_spec())

    assert "Nova" in prompt
    assert "Milo" in prompt
    assert "<d>[English] We go now.</d>" in prompt
    assert "SPEAKER HANDOFF PROTOCOL" in prompt
    assert "Luca" not in prompt
    assert "Alberto" not in prompt


def test_clip_spec_rejects_mismatched_first_speaker() -> None:
    with pytest.raises(ValidationError, match="first_speaker"):
        ClipSpec.model_validate({**_spec().model_dump(), "first_speaker": "S-B"})


def test_story_packet_requires_meaningful_state_change() -> None:
    with pytest.raises(ValidationError, match="meaningful Beat change"):
        StoryPacket(
            episode_title="Episode",
            act_title="Act",
            scene_title="Scene",
            beat_title="Beat",
            goal="goal",
            conflict="conflict",
            entry_state={"location": "harbor"},
            required_change="change",
            exit_state={"location": "harbor"},
        )
