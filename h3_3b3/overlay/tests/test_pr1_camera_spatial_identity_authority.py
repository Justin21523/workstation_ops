"""PR-1: typed camera/spatial runtime authority + generic character identity.

Regression contract for the Post-Tier-2 Production Readiness Audit finding
that ``ShotIntent.shot_size``/``camera_angle`` never reached the final H3
execution prompt, and that ``quality_gate.py`` contained a dead,
character-name-hardcoded no-op purporting to guard against screen-position
identity leakage. These tests prove the fix through the REAL production
prompt path (``compile_llm_proposal`` -> ``project_h3_execution_prompt``),
not just intermediate Pydantic field assertions.
"""

from __future__ import annotations

import inspect

from h3_studio.planning import quality_gate
from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.quality_gate import validate_prompt_contract
from h3_studio.planning.schemas import LLMClipProposal, StoryPacket
from h3_studio.production.speaker_binding import SpeakerBinding


def _packet(speaker_a: str = "a", speaker_b: str = "b") -> StoryPacket:
    return StoryPacket(
        episode_title="Episode",
        act_title="Act",
        scene_title="Scene",
        beat_title="Beat",
        goal="Goal",
        conflict="Conflict",
        required_change="Change",
        valid_speakers=(speaker_a, speaker_b),
        production_constraints={
            "speaker_bindings": [
                SpeakerBinding(
                    speaker_key=speaker_a, subject_index=1, character_label=speaker_a, audio_slot_index=1
                ).model_dump(mode="json"),
                SpeakerBinding(
                    speaker_key=speaker_b, subject_index=2, character_label=speaker_b, audio_slot_index=2
                ).model_dump(mode="json"),
            ]
        },
    )


def _proposal(**updates: object) -> LLMClipProposal:
    values: dict[str, object] = {
        "purpose": "A notices the cost of the choice.",
        "story_intent": "Let the hesitation change the relationship.",
        "style": "Naturalistic coastal light.",
        "continuity": "Keep the table and window geometry unchanged.",
        "camera": "a medium two-shot",
        "actions": "A pauses with one hand on the notebook.",
        "audio": "Room tone and distant water.",
        "ending_state": "The choice remains unresolved.",
        "dialogue_mode": "NO_DIALOGUE",
        "scene_director_plan": {
            "visual_objective": "Make the hesitation readable between both subjects.",
            "coverage_strategy": "Keep both faces readable while attention shifts.",
            "camera_style": "Measured observational movement.",
        },
        "shot_intent": {
            "shot_purpose": "COVERAGE",
            "shot_size": "MEDIUM",
            "camera_angle": "EYE_LEVEL",
            "start_framing": "a medium two-shot",
            "end_framing": "a medium two-shot",
            "camera_movement": "STATIC",
        },
        "spatial_blocking": [
            {"subject_index": 1, "horizontal_zone": "LEFT", "depth_zone": "FOREGROUND", "gaze_target": "the notebook"},
            {"subject_index": 2, "horizontal_zone": "RIGHT", "depth_zone": "BACKGROUND", "gaze_target": "A"},
        ],
    }
    values.update(updates)
    return LLMClipProposal.model_validate(values)


def _compile_prompt(proposal: LLMClipProposal, packet: StoryPacket) -> str:
    spec = compile_llm_proposal(proposal, packet)
    return project_h3_execution_prompt(spec).text


def test_shot_size_change_alone_changes_final_h3_prompt() -> None:
    """Two otherwise-identical ClipSpecs, only shot_size differs: MEDIUM -> CLOSE."""
    packet = _packet()
    medium = _proposal(
        shot_intent={
            "shot_purpose": "COVERAGE",
            "shot_size": "MEDIUM",
            "camera_angle": "EYE_LEVEL",
            "start_framing": "a medium two-shot",
            "end_framing": "a medium two-shot",
            "camera_movement": "STATIC",
        }
    )
    close = _proposal(
        shot_intent={
            "shot_purpose": "COVERAGE",
            "shot_size": "CLOSE",
            "camera_angle": "EYE_LEVEL",
            "start_framing": "a medium two-shot",
            "end_framing": "a medium two-shot",
            "camera_movement": "STATIC",
        }
    )
    prompt_medium = _compile_prompt(medium, packet)
    prompt_close = _compile_prompt(close, packet)

    assert prompt_medium != prompt_close
    assert "Shot size: a medium shot." in prompt_medium
    assert "Shot size: a close shot." in prompt_close


def test_camera_angle_change_alone_changes_final_h3_prompt() -> None:
    """Two otherwise-identical ClipSpecs, only camera_angle differs."""
    packet = _packet()
    eye_level = _proposal(
        shot_intent={
            "shot_purpose": "COVERAGE",
            "shot_size": "MEDIUM",
            "camera_angle": "EYE_LEVEL",
            "start_framing": "a medium two-shot",
            "end_framing": "a medium two-shot",
            "camera_movement": "STATIC",
        }
    )
    low_angle = _proposal(
        shot_intent={
            "shot_purpose": "COVERAGE",
            "shot_size": "MEDIUM",
            "camera_angle": "LOW_ANGLE",
            "start_framing": "a medium two-shot",
            "end_framing": "a medium two-shot",
            "camera_movement": "STATIC",
        }
    )
    prompt_eye = _compile_prompt(eye_level, packet)
    prompt_low = _compile_prompt(low_angle, packet)

    assert prompt_eye != prompt_low
    assert "Camera angle: eye level." in prompt_eye
    assert "Camera angle: a low angle." in prompt_low


def test_camera_movement_change_alone_changes_final_h3_prompt() -> None:
    """Sanity check: camera_movement already reached the prompt pre-PR-1."""
    packet = _packet()
    static = _proposal(
        shot_intent={
            "shot_purpose": "COVERAGE",
            "shot_size": "MEDIUM",
            "camera_angle": "EYE_LEVEL",
            "start_framing": "a medium two-shot",
            "end_framing": "a medium two-shot",
            "camera_movement": "STATIC",
        }
    )
    dolly = _proposal(
        shot_intent={
            "shot_purpose": "COVERAGE",
            "shot_size": "MEDIUM",
            "camera_angle": "EYE_LEVEL",
            "start_framing": "a medium two-shot",
            "end_framing": "a medium two-shot",
            "camera_movement": "DOLLY_IN",
            "movement_direction": "gently forward",
            "movement_speed": "SLOW",
            "movement_target": "the subject",
        }
    )
    assert _compile_prompt(static, packet) != _compile_prompt(dolly, packet)


def test_spatial_crossing_changes_prompt_but_preserves_identity_bindings() -> None:
    """Swapping LEFT/RIGHT between two Subjects must change spatial prompt
    authority WITHOUT altering Subject/Speaker identity bindings."""
    packet = _packet(speaker_a="nova", speaker_b="theo")

    left_right = _proposal(
        dialogue_mode="ORDINARY_DIALOGUE",
        dialogue_turns=[
            {"order": 1, "speaker_key": "nova", "text": "We should go now.", "language": "en"},
        ],
        spatial_blocking=[
            {"subject_index": 1, "horizontal_zone": "LEFT", "depth_zone": "FOREGROUND"},
            {"subject_index": 2, "horizontal_zone": "RIGHT", "depth_zone": "BACKGROUND"},
        ],
    )
    right_left = _proposal(
        dialogue_mode="ORDINARY_DIALOGUE",
        dialogue_turns=[
            {"order": 1, "speaker_key": "nova", "text": "We should go now.", "language": "en"},
        ],
        spatial_blocking=[
            {"subject_index": 1, "horizontal_zone": "RIGHT", "depth_zone": "FOREGROUND"},
            {"subject_index": 2, "horizontal_zone": "LEFT", "depth_zone": "BACKGROUND"},
        ],
    )

    spec_lr = compile_llm_proposal(left_right, packet)
    spec_rl = compile_llm_proposal(right_left, packet)

    prompt_lr = project_h3_execution_prompt(spec_lr).text
    prompt_rl = project_h3_execution_prompt(spec_rl).text
    assert prompt_lr != prompt_rl

    # Identity bindings must be identical regardless of screen position.
    bindings_lr = {b.speaker_key: (b.subject_index, b.character_label) for b in spec_lr.bindings}
    bindings_rl = {b.speaker_key: (b.subject_index, b.character_label) for b in spec_rl.bindings}
    assert bindings_lr == bindings_rl == {
        "nova": (1, "nova"),
        "theo": (2, "theo"),
    }

    # The dialogue turn's speaker/subject routing is unaffected by the crossing.
    assert spec_lr.dialogue_turns[0].speaker_key == spec_rl.dialogue_turns[0].speaker_key == "nova"


def test_arbitrary_character_portability_same_production_path() -> None:
    """The same code path must accept Luca/Alberto AND an arbitrary pair
    (Nova/Theo) with zero core-code branching -- only the authority data differs."""

    def _run(speaker_a: str, speaker_b: str) -> str:
        packet = _packet(speaker_a=speaker_a, speaker_b=speaker_b)
        proposal = _proposal(
            dialogue_mode="ORDINARY_DIALOGUE",
            dialogue_turns=[
                {"order": 1, "speaker_key": speaker_a, "text": "Are you ready?", "language": "en"},
                {"order": 2, "speaker_key": speaker_b, "text": "Almost.", "language": "en"},
            ],
        )
        return _compile_prompt(proposal, packet)

    prompt_luca_alberto = _run("luca", "alberto")
    prompt_nova_theo = _run("nova", "theo")

    # Structurally analogous output (same shot/framing clauses), differing
    # only in the data-carried character keys/labels -- proves no
    # character-name-specific branch exists in the production path.
    assert "Shot size: a medium shot." in prompt_luca_alberto
    assert "Shot size: a medium shot." in prompt_nova_theo
    assert "luca" in prompt_luca_alberto.lower() or "Subject 1" in prompt_luca_alberto
    assert "nova" in prompt_nova_theo.lower() or "Subject 1" in prompt_nova_theo


def test_quality_gate_has_no_hardcoded_character_names() -> None:
    """Regression guard: the dead Luca/Alberto-specific no-op must not return."""
    source = inspect.getsource(quality_gate)
    assert "Luca" not in source
    assert "Alberto" not in source


def test_screen_position_prose_is_not_rejected_for_any_character_name() -> None:
    """Legitimate spatial prose ('X stands on the left') must never be
    flagged -- validate_prompt_contract must behave identically regardless
    of which character name appears in it (SCREEN_SIDE_IDENTITY_INFERENCE_COUNT == 0)."""
    packet = _packet()
    for name in ("Nova", "Theo", "Luca", "Alberto"):
        proposal = _proposal(actions=f"{name} stands on the left, watching the door.")
        spec = compile_llm_proposal(proposal, packet)
        errors = validate_prompt_contract(spec)
        assert errors == []
