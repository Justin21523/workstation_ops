"""LF2-R4T-F13 real-production finding (Clip 7, live Luca episode):
voice-authority parity for a Clip with 2+ simultaneous active speakers.

slot_index is scoped per reference kind (AUDIO slot 1 and PICTURE slot 1 are
different physical references), but a prior version of
build_active_speech_bindings keyed its staged-reference lookup by bare
slot_index -- a staged PICTURE record silently overwrote the staged AUDIO
record at the same slot number, so every active dialogue turn resolved the
wrong (picture) expected_path/checksum and VOICE_AUTHORITY_PARITY_FAILED
fired on every turn, every time a Clip had 2+ simultaneous speakers.
"""

from __future__ import annotations

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import DialogueTurn
from h3_studio.production.voice_authority import build_active_speech_bindings
from h3_studio.workflows.injector import ReferenceInjection


def _spec(*, dialogue_turns: tuple[DialogueTurn, ...]) -> ClipSpec:
    from h3_studio.production.speaker_binding import SpeakerBinding

    return ClipSpec(
        purpose="Reunion greeting",
        story_intent="Both speak at once",
        style="cinematic",
        continuity="continue",
        camera="medium two-shot",
        actions="They greet each other.",
        audio="ambience only",
        ending_state="They stand close.",
        bindings=(
            SpeakerBinding(
                speaker_key="s1", subject_index=1, character_label="Luca",
                picture_slot_indexes=(1,), audio_slot_index=1,
            ),
            SpeakerBinding(
                speaker_key="s2", subject_index=2, character_label="Alberto",
                picture_slot_indexes=(2,), audio_slot_index=2,
            ),
        ),
        dialogue_turns=dialogue_turns,
    )


def _references() -> tuple[ReferenceInjection, ...]:
    # Deliberately ordered AUDIO-then-PICTURE (matching the real preset
    # resolution order) with AUDIO and PICTURE sharing slot_index 1/2 --
    # exactly the collision shape found in real production.
    return (
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO, slot_index=1,
            input_path="staged/audio_luca.mp4", speaker_key="s1", checksum="audio-luca-checksum",
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO, slot_index=2,
            input_path="staged/audio_alberto.mp4", speaker_key="s2", checksum="audio-alberto-checksum",
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE, slot_index=1,
            input_path="staged/picture_luca.png", checksum="picture-luca-checksum",
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE, slot_index=2,
            input_path="staged/picture_alberto.png", checksum="picture-alberto-checksum",
        ),
    )


def _staged_records() -> list[dict[str, object]]:
    # Same AUDIO-then-PICTURE order as staging would actually produce.
    return [
        {
            "slot_kind": "AUDIO", "slot_index": 1,
            "staged_input_path": "staged/audio_luca.mp4", "destination_checksum": "audio-luca-checksum",
        },
        {
            "slot_kind": "AUDIO", "slot_index": 2,
            "staged_input_path": "staged/audio_alberto.mp4", "destination_checksum": "audio-alberto-checksum",
        },
        {
            "slot_kind": "PICTURE", "slot_index": 1,
            "staged_input_path": "staged/picture_luca.png", "destination_checksum": "picture-luca-checksum",
        },
        {
            "slot_kind": "PICTURE", "slot_index": 2,
            "staged_input_path": "staged/picture_alberto.png", "destination_checksum": "picture-alberto-checksum",
        },
    ]


def _api_prompt() -> dict[str, dict[str, object]]:
    return {
        "10": {"class_type": "LoadAudio", "inputs": {"audio": "staged/audio_luca.mp4"}},
        "11": {"class_type": "LoadAudio", "inputs": {"audio": "staged/audio_alberto.mp4"}},
        "20": {"class_type": "LoadImage", "inputs": {"image": "staged/picture_luca.png"}},
        "21": {"class_type": "LoadImage", "inputs": {"image": "staged/picture_alberto.png"}},
    }


def test_two_simultaneous_speakers_resolve_correctly_despite_shared_slot_numbers() -> None:
    spec = _spec(
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="s2", text="Luca!"),
            DialogueTurn(order=2, speaker_key="s1", text="Alberto!"),
        )
    )
    result = build_active_speech_bindings(
        spec, _references(), _api_prompt(), staged_references=_staged_records()
    )
    assert result["valid"] is True, result["errors"]
    assert result["errors"] == []


def test_single_speaker_still_resolves_correctly() -> None:
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="Alberto!"),))
    result = build_active_speech_bindings(
        spec, _references(), _api_prompt(), staged_references=_staged_records()
    )
    assert result["valid"] is True, result["errors"]
