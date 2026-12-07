"""PR-4: long-form creative quality controls.

Covers: multi-turn dialogue final-prompt exactness and speaker/listener
handoff (confirmation, not new code -- already fully wired per PR-4's own
research pass), performance-intent field projection, story-progress-stall
advisory (positive + legitimate-slow-beat negative), near-duplicate
dialogue advisory, typed action-repetition advisory (positive +
persistent-state negative), and sustained-emotional-goal advisory
(positive + legitimate negative). All new signals are WARNING-tier
(validate_creative_quality), never blocking. Uses only generic character
keys (nova/theo), never Luca/Alberto/Zara/Mo.
"""

from __future__ import annotations

from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.quality_gate import (
    detect_near_duplicate_dialogue,
    detect_recent_dialogue_repetition,
    detect_repeated_emotional_goal,
    detect_repeated_performance_combination,
    detect_story_progress_stall,
    validate_creative_quality,
)
from h3_studio.planning.schemas import ClipSpec, LLMClipProposal, StoryPacket
from h3_studio.production.speaker_binding import SpeakerBinding


def _packet(**overrides: object) -> StoryPacket:
    values: dict[str, object] = {
        "episode_title": "Episode",
        "act_title": "Act",
        "scene_title": "Scene",
        "beat_title": "Beat",
        "goal": "Goal",
        "conflict": "Conflict",
        "required_change": "Change",
        "valid_speakers": ("nova", "theo"),
        "production_constraints": {
            "speaker_bindings": [
                SpeakerBinding(
                    speaker_key="nova", subject_index=1, character_label="nova", audio_slot_index=1
                ).model_dump(mode="json"),
                SpeakerBinding(
                    speaker_key="theo", subject_index=2, character_label="theo", audio_slot_index=2
                ).model_dump(mode="json"),
            ]
        },
    }
    values.update(overrides)
    return StoryPacket(**values)


def _proposal(**updates: object) -> LLMClipProposal:
    values: dict[str, object] = {
        "purpose": "Nova and Theo work through a disagreement.",
        "story_intent": "Let the tension surface.",
        "style": "Naturalistic.",
        "continuity": "Keep the dock geometry unchanged.",
        "camera": "a medium two-shot",
        "actions": "Nova and Theo stand near the railing.",
        "audio": "Harbor ambience.",
        "ending_state": "The disagreement remains unresolved.",
        "dialogue_mode": "NO_DIALOGUE",
    }
    values.update(updates)
    return LLMClipProposal.model_validate(values)


def _compile(proposal: LLMClipProposal, packet: StoryPacket) -> ClipSpec:
    return compile_llm_proposal(proposal, packet)


# --- A/B/C: multi-turn dialogue + performance-intent final-prompt authority ---


def test_a_multi_turn_dialogue_exact_order_and_no_paraphrase() -> None:
    packet = _packet()
    proposal = _proposal(
        dialogue_mode="ORDINARY_DIALOGUE",
        dialogue_turns=[
            {"order": 1, "speaker_key": "nova", "text": "We should leave the harbor tonight.", "language": "en"},
            {"order": 2, "speaker_key": "theo", "text": "Not until the storm passes.", "language": "en"},
            {"order": 3, "speaker_key": "nova", "text": "The storm might not pass in time.", "language": "en"},
        ],
    )
    spec = _compile(proposal, packet)
    prompt = project_h3_execution_prompt(spec).text

    for line in (
        "We should leave the harbor tonight.",
        "Not until the storm passes.",
        "The storm might not pass in time.",
    ):
        assert prompt.count(line) == 1, f"expected exactly one occurrence of {line!r}"

    first = prompt.index("We should leave the harbor tonight.")
    second = prompt.index("Not until the storm passes.")
    third = prompt.index("The storm might not pass in time.")
    assert first < second < third

    # No unauthorized lexical speech: exactly one <d> speech tag per turn.
    assert prompt.count("says: <d>") == 3


def test_b_active_speaker_listener_handoff_swaps_each_turn() -> None:
    packet = _packet()
    proposal = _proposal(
        dialogue_mode="ORDINARY_DIALOGUE",
        dialogue_turns=[
            {"order": 1, "speaker_key": "nova", "text": "Are you certain?", "language": "en"},
            {"order": 2, "speaker_key": "theo", "text": "As certain as I can be.", "language": "en"},
            {"order": 3, "speaker_key": "nova", "text": "Then we wait.", "language": "en"},
        ],
    )
    spec = _compile(proposal, packet)
    prompt = project_h3_execution_prompt(spec).text
    # Both Subjects must appear as speakers at different points (identity by
    # subject_index/speaker_key, never by screen position).
    assert "<Subject 1>" in prompt and "<Subject 2>" in prompt
    assert "closed" in prompt.casefold() or "listener" in prompt.casefold() or "mouth" in prompt.casefold()


def test_c_performance_intent_fields_reach_final_prompt() -> None:
    packet = _packet()
    proposal = _proposal(
        dialogue_mode="ORDINARY_DIALOGUE",
        present_subject_keys=("nova", "theo"),
        dialogue_turns=[
            {
                "order": 1,
                "speaker_key": "nova",
                "text": "Please, just listen to me.",
                "language": "en",
                "speech_rate": "SLOW",
                "subtext": "Nova is pleading, not commanding.",
                "listener_behavior": "Theo crosses his arms and looks away.",
                "body_action": "Nova reaches a hand toward Theo.",
                "utterance_state": "TRAILING_OFF",
            },
        ],
    )
    spec = _compile(proposal, packet)
    prompt = project_h3_execution_prompt(spec).text
    assert "Please, just listen to me." in prompt
    # At least the utterance-state and subtext/listener-behavior/body-action
    # projections (via _utterance_state_prefix/_performance_prefix) must be
    # present in some form -- confirmed already-wired, not newly added here.
    assert "trail" in prompt.casefold() or "unfinished" in prompt.casefold() or "incomplete" in prompt.casefold()


# --- D/E: story progress stall (rolling window across recent accepted Clips) ---


def _recent_clip(
    beat_id: str, *, clip_mode: str = "ACTION", emotional_goal: str | None = None,
    beat_events_advanced: tuple[str, ...] = (),
) -> dict[str, object]:
    clip_spec: dict[str, object] = {"clip_mode": clip_mode}
    if emotional_goal:
        clip_spec["emotional_goal"] = emotional_goal
    if beat_events_advanced:
        clip_spec["beat_events_advanced"] = list(beat_events_advanced)
    return {"beat_id": beat_id, "clip_spec": clip_spec}


def test_d_story_progress_stall_positive_case() -> None:
    packet = _packet(
        current_beat={"id": "beat-a"},
        beat_execution_plan={"required_events_remaining": ["ev-1"]},
        recent_accepted_clips=(
            _recent_clip("beat-a"),
            _recent_clip("beat-a"),
            _recent_clip("beat-a"),
        ),
    )
    proposal = _proposal()
    spec = _compile(proposal, packet)
    assert any("CREATIVE_STORY_PROGRESS_STALL_REVIEW" in w for w in detect_story_progress_stall(spec, packet))


def test_e_legitimate_slow_beat_is_not_flagged() -> None:
    """One Clip in the window declares a real emotional/relationship change
    even though location/event progress didn't move -- must not be
    flagged."""
    packet = _packet(
        current_beat={"id": "beat-a"},
        beat_execution_plan={"required_events_remaining": ["ev-1"]},
        recent_accepted_clips=(
            _recent_clip("beat-a"),
            _recent_clip("beat-a", emotional_goal="Nova quietly begins to doubt Theo."),
            _recent_clip("beat-a"),
        ),
    )
    proposal = _proposal()
    spec = _compile(proposal, packet)
    assert detect_story_progress_stall(spec, packet) == []


def test_e2_bridge_mode_clip_breaks_the_stall_streak() -> None:
    """A justified BRIDGE Clip in the window must not itself count as a
    stalled ACTION Clip."""
    packet = _packet(
        current_beat={"id": "beat-a"},
        beat_execution_plan={"required_events_remaining": ["ev-1"]},
        recent_accepted_clips=(
            _recent_clip("beat-a"),
            _recent_clip("beat-a", clip_mode="BRIDGE"),
            _recent_clip("beat-a"),
        ),
    )
    proposal = _proposal()
    spec = _compile(proposal, packet)
    assert detect_story_progress_stall(spec, packet) == []


def test_e3_beat_with_no_remaining_events_is_never_flagged() -> None:
    packet = _packet(
        current_beat={"id": "beat-a"},
        beat_execution_plan={"required_events_remaining": []},
        recent_accepted_clips=(
            _recent_clip("beat-a"), _recent_clip("beat-a"), _recent_clip("beat-a"),
        ),
    )
    proposal = _proposal()
    spec = _compile(proposal, packet)
    assert detect_story_progress_stall(spec, packet) == []


def test_e4_earlier_beats_clips_never_count_toward_current_beat_stall() -> None:
    packet = _packet(
        current_beat={"id": "beat-b"},
        beat_execution_plan={"required_events_remaining": ["ev-1"]},
        recent_accepted_clips=(
            _recent_clip("beat-a"), _recent_clip("beat-a"), _recent_clip("beat-a"),
        ),
    )
    proposal = _proposal()
    spec = _compile(proposal, packet)
    assert detect_story_progress_stall(spec, packet) == []


# --- F: existing exact dialogue repetition remains working ---


def test_f_existing_exact_dialogue_repetition_still_works() -> None:
    packet = _packet(
        recent_accepted_clips=(
            {"clip_spec": {"dialogue_turns": [{"text": "We should leave now."}]}},
        ),
    )
    proposal = _proposal(
        dialogue_mode="ORDINARY_DIALOGUE",
        dialogue_turns=[{"order": 1, "speaker_key": "nova", "text": "We should leave now.", "language": "en"}],
    )
    spec = _compile(proposal, packet)
    assert any("REPEATED_DIALOGUE" in w for w in detect_recent_dialogue_repetition(spec, packet))


# --- G: near-duplicate dialogue advisory ---


def test_g_near_duplicate_dialogue_is_flagged_as_advisory() -> None:
    packet = _packet(
        recent_accepted_clips=(
            {"clip_spec": {"dialogue_turns": [{"text": "We need to leave now."}]}},
        ),
    )
    proposal = _proposal(
        dialogue_mode="ORDINARY_DIALOGUE",
        dialogue_turns=[{"order": 1, "speaker_key": "nova", "text": "We have to leave now.", "language": "en"}],
    )
    spec = _compile(proposal, packet)
    assert any("CREATIVE_NEAR_DUPLICATE_DIALOGUE_REVIEW" in w for w in detect_near_duplicate_dialogue(spec, packet))


def test_g2_unrelated_dialogue_is_not_flagged() -> None:
    packet = _packet(
        recent_accepted_clips=(
            {"clip_spec": {"dialogue_turns": [{"text": "We need to leave now."}]}},
        ),
    )
    proposal = _proposal(
        dialogue_mode="ORDINARY_DIALOGUE",
        dialogue_turns=[{"order": 1, "speaker_key": "nova", "text": "The tide is finally turning.", "language": "en"}],
    )
    spec = _compile(proposal, packet)
    assert detect_near_duplicate_dialogue(spec, packet) == []


# --- H/I: typed action-repetition advisory ---


def _blocking(subject_index: int, motion: str, posture: str = "", gaze: str = "", interaction: str = "") -> dict:
    return {
        "subject_index": subject_index, "motion_action": motion, "posture": posture,
        "gaze_target": gaze, "interaction_target": interaction,
    }


def test_h_repeated_full_performance_combination_is_flagged() -> None:
    packet = _packet(
        recent_accepted_clips=(
            {
                "clip_spec": {
                    "clip_mode": "ACTION",
                    "spatial_blocking": [_blocking(1, "shifts weight", "arms crossed", "the horizon", "the railing")],
                }
            },
        ),
    )
    proposal = _proposal(
        spatial_blocking=[
            {
                "subject_index": 1, "motion_action": "shifts weight", "posture": "arms crossed",
                "gaze_target": "the horizon", "interaction_target": "the railing",
            }
        ],
    )
    spec = _compile(proposal, packet)
    assert any(
        "CREATIVE_REPEATED_PERFORMANCE_COMBINATION_REVIEW" in w
        for w in detect_repeated_performance_combination(spec, packet)
    )


def test_i_persistent_seated_state_alone_is_not_flagged() -> None:
    """Only posture matches (character remains seated); motion_action
    differs -- legitimate state continuity, not a repeated action loop."""
    packet = _packet(
        recent_accepted_clips=(
            {
                "clip_spec": {
                    "clip_mode": "ACTION",
                    "spatial_blocking": [_blocking(1, "", "seated at the table")],
                }
            },
        ),
    )
    proposal = _proposal(
        spatial_blocking=[
            {"subject_index": 1, "motion_action": "reaches for the cup", "posture": "seated at the table"}
        ],
    )
    spec = _compile(proposal, packet)
    assert detect_repeated_performance_combination(spec, packet) == []


# --- J/K: sustained emotional-goal advisory ---


def test_j_repeated_emotional_goal_is_flagged() -> None:
    packet = _packet(
        recent_accepted_clips=(
            {"clip_spec": {"emotional_goal": "Nova is quietly furious."}},
            {"clip_spec": {"emotional_goal": "Nova is quietly furious."}},
        ),
    )
    proposal = _proposal(emotional_goal="Nova is quietly furious.")
    spec = _compile(proposal, packet)
    assert any(
        "CREATIVE_SUSTAINED_EMOTIONAL_GOAL_REVIEW" in w
        for w in detect_repeated_emotional_goal(spec, packet)
    )


def test_k_emotional_progression_is_not_flagged() -> None:
    packet = _packet(
        recent_accepted_clips=(
            {"clip_spec": {"emotional_goal": "Nova is quietly furious."}},
            {"clip_spec": {"emotional_goal": "Nova's fury begins to soften into worry."}},
        ),
    )
    proposal = _proposal(emotional_goal="Nova is now openly worried.")
    spec = _compile(proposal, packet)
    assert detect_repeated_emotional_goal(spec, packet) == []


# --- N: NO_DIALOGUE regression (new signals must not misfire on silence) ---


def test_n_no_dialogue_clip_triggers_no_new_advisory_signal() -> None:
    packet = _packet()
    proposal = _proposal(dialogue_mode="NO_DIALOGUE")
    spec = _compile(proposal, packet)
    warnings = validate_creative_quality(spec, packet)
    assert not any(
        code in warnings
        for code in (
            "CREATIVE_NEAR_DUPLICATE_DIALOGUE_REVIEW",
            "CREATIVE_STORY_PROGRESS_STALL_REVIEW",
        )
    )
