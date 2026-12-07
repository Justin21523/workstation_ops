from types import SimpleNamespace

from h3_studio.planning.dialogue_mode_envelope import _allowed_modes
from h3_studio.story.speech_authority import (
    SpeechRequirement,
    beat_speech_requirement,
    resolve_packet_speech_authority,
    set_beat_speech_requirement,
)


def test_explicit_requirement_is_stored_in_existing_entry_state_envelope() -> None:
    state = set_beat_speech_requirement({}, SpeechRequirement.REQUIRED)
    beat = SimpleNamespace(entry_state_json=state)
    assert beat_speech_requirement(beat) is SpeechRequirement.REQUIRED
    assert state["production_authority"]["source"] == "STORY_AUTHORING"


def test_mapping_snapshot_is_read_like_an_orm_beat() -> None:
    state = set_beat_speech_requirement({}, "FORBIDDEN", source="BEAT_AUTHORITY")
    assert beat_speech_requirement({"entry_state": state}) is SpeechRequirement.FORBIDDEN


def test_exact_authored_text_elevates_legacy_optional_without_keyword_inference() -> None:
    beat = {"entry_state": {}}
    authority = resolve_packet_speech_authority(
        beat,
        authored_dialogue_lines=({"speaker_key": "s1", "text": "A completely ordinary line."},),
    )
    assert authority.speech_requirement is SpeechRequirement.REQUIRED
    assert authority.source == "AUTHORED_DIALOGUE"


def test_explicit_forbidden_wins_when_no_authored_text_exists() -> None:
    beat = {"entry_state": set_beat_speech_requirement({}, "FORBIDDEN")}
    authority = resolve_packet_speech_authority(beat)
    assert authority.speech_requirement is SpeechRequirement.FORBIDDEN


def test_stage_a_modes_are_backend_constrained() -> None:
    assert _allowed_modes(
        valid_speaker_count=2,
        authoritative_dialogue_obligation=False,
        speech_requirement=SpeechRequirement.REQUIRED,
    ) == ("ORDINARY_DIALOGUE", "MULTI_TURN_ARC")
    assert _allowed_modes(
        valid_speaker_count=2,
        authoritative_dialogue_obligation=False,
        speech_requirement=SpeechRequirement.FORBIDDEN,
    ) == ("NO_DIALOGUE",)
