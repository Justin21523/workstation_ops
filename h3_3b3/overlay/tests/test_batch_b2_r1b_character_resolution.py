"""Batch B2-R1B -- structured character resolution fix regression suite.

Covers the fix to ``h3_execution_prompt.py::_absent_character_labels`` /
``_present_subject_keys_was_backend_inferred``: a known/bound character who
is merely not an active dialogue speaker this render (present_subject_keys
narrowed by ``execution_contract.py``'s deterministic, active-speaker-only
inference -- ``field_provenance["present_subject_keys"] == "BACKEND_COMPILER"``)
must never be treated as an absent-character identity leak, while an
EXPLICIT narrowing (LLM-declared, or no provenance info at all) remains
fully authoritative, exactly as before this fix.

All fixtures use generic Character C / Character D naming -- never
Luca/Alberto -- per the batch's explicit no-hardcoding requirement.
"""

from __future__ import annotations

import pytest

from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.h3_execution_prompt import (
    H3PromptCompilationError,
    _absent_character_labels,
    project_h3_execution_prompt,
)
from h3_studio.planning.schemas import (
    ClipSpec,
    ExecutableClipSpec,
    LLMClipProposal,
    LLMDialogueTurn,
    StoryPacket,
)
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding

CHAR_C = SpeakerBinding(speaker_key="c", subject_index=1, character_label="Character C", audio_slot_index=1)
CHAR_D = SpeakerBinding(speaker_key="d", subject_index=2, character_label="Character D", audio_slot_index=2)


def _executable_spec(**overrides: object) -> ExecutableClipSpec:
    base: dict[str, object] = {
        "purpose": "advance the scene",
        "story_intent": "They continue toward the harbor.",
        "style": "cinematic",
        "continuity": "continue",
        "camera": "medium",
        "actions": "The pair walk on.",
        "audio": "harbor ambience",
        "ending_state": "The scene holds.",
        "bindings": (CHAR_C, CHAR_D),
        "present_subject_keys": ("c",),
        "dialogue_turns": (DialogueTurn(order=1, speaker_key="c", text="I can't wait to tell you everything."),),
        "first_speaker": "c",
        "last_speaker": "c",
        "proposal_sha256": "a" * 64,
        "compiled_authority_hash": "b" * 64,
        "field_provenance": {"present_subject_keys": "BACKEND_COMPILER"},
    }
    base.update(overrides)
    return ExecutableClipSpec.model_validate(base)


def _plain_spec(**overrides: object) -> ClipSpec:
    base: dict[str, object] = {
        "purpose": "advance the scene",
        "story_intent": "They continue toward the harbor.",
        "style": "cinematic",
        "continuity": "continue",
        "camera": "medium",
        "actions": "The pair walk on.",
        "audio": "harbor ambience",
        "ending_state": "The scene holds.",
        "bindings": (CHAR_C, CHAR_D),
        "present_subject_keys": ("c",),
    }
    base.update(overrides)
    return ClipSpec.model_validate(base)


def _packet(**overrides: object) -> StoryPacket:
    base: dict[str, object] = {
        "episode_title": "Episode A",
        "act_title": "Act A",
        "scene_title": "Harbor Scene",
        "beat_title": "Beat A",
        "current_act": {"id": "act-a"},
        "current_scene": {"id": "scene-a"},
        "current_beat": {
            "id": "beat-a", "required_events": [],
            "min_clip_budget": 3, "target_clip_budget": 4, "max_clip_budget": 5,
        },
        "goal": "Advance the beat",
        "conflict": "Hesitation",
        "required_change": "Move forward",
        "current_temporal_authority": {"time_of_day": "late golden hour", "lighting_phase": "golden hour"},
        "valid_speakers": ("c", "d"),
        "clip_planning_envelope": {"temporal_transition_authorized": False},
        "beat_execution_plan": {
            "accepted_clip_count": 0, "min_clip_budget": 3, "target_clip_budget": 4,
            "max_clip_budget": 5, "required_events_remaining": [],
        },
    }
    base.update(overrides)
    return StoryPacket.model_validate(base)


def _proposal(**overrides: object) -> LLMClipProposal:
    base: dict[str, object] = {
        "purpose": "advance the scene",
        "story_intent": "They continue toward the harbor.",
        "style": "cinematic",
        "continuity": "continue",
        "camera": "medium",
        "actions": "The pair walk on.",
        "audio": "harbor ambience",
        "ending_state": "The scene holds.",
    }
    base.update(overrides)
    return LLMClipProposal.model_validate(base)


def _bindings() -> tuple[SpeakerBinding, SpeakerBinding]:
    return (CHAR_C, CHAR_D)


# ---------------------------------------------------------------------------
# 1. Known/bound silent character in prose, not active speaker -> PASS
# ---------------------------------------------------------------------------


def test_silent_known_character_backend_inferred_presence_not_leaked() -> None:
    spec = _executable_spec(story_intent="Character D's smile returns to its warm baseline as Character C keeps talking.")
    assert _absent_character_labels(spec) == []
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    assert "Character D" in result.sections["detailed_description"]


# ---------------------------------------------------------------------------
# 2. Narrative-only known character mention -> PASS
# ---------------------------------------------------------------------------


def test_narrative_only_known_character_mention_allowed() -> None:
    spec = _executable_spec(purpose="Character C remembers Character D's advice from the dock.")
    project_h3_execution_prompt(spec, speaker_audio_tags={})  # must not raise


# ---------------------------------------------------------------------------
# 3. Unknown/unbound character reference still blocks (structural path)
# ---------------------------------------------------------------------------


def test_unbound_speaker_in_dialogue_still_blocks_structurally() -> None:
    """No mechanism in this codebase (before or after this fix) performs
    free-text NLP name detection for a character with ZERO structured
    reference anywhere (see B2-R1A root_cause_analysis.md) -- that remains
    an honest, out-of-scope gap, not silently claimed as solved here. What
    IS proven to still block is a genuinely unbound speaker_key referenced
    through any STRUCTURED field (dialogue_turns / present_subject_keys),
    exactly as before this fix."""
    proposal = _proposal(dialogue_turns=(LLMDialogueTurn(order=1, speaker_key="unknown_npc", text="Wait."),))
    with pytest.raises(ValueError, match=r"PRESENT_SUBJECT_KEYS_UNRESOLVED|unbound|active speaker"):
        compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())


def test_unbound_present_subject_key_still_rejected() -> None:
    proposal = _proposal(present_subject_keys=("unknown_npc",))
    with pytest.raises(ValueError, match="PRESENT_SUBJECT_KEYS_UNRESOLVED"):
        compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())


# ---------------------------------------------------------------------------
# 4. Known active speaker, valid mapping -> PASS
# ---------------------------------------------------------------------------


def test_known_active_speaker_valid_mapping_pass() -> None:
    proposal = _proposal(dialogue_turns=(LLMDialogueTurn(order=1, speaker_key="c", text="Ready?"),))
    spec = compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())
    project_h3_execution_prompt(spec, speaker_audio_tags={"c": "<Audio 1>"})  # must not raise


# ---------------------------------------------------------------------------
# 5. Dialogue speaker missing mapping -> BLOCK
# ---------------------------------------------------------------------------


def test_dialogue_speaker_not_in_explicit_present_subject_keys_blocks() -> None:
    proposal = _proposal(
        present_subject_keys=("c",),
        dialogue_turns=(LLMDialogueTurn(order=1, speaker_key="d", text="Wait."),),
    )
    with pytest.raises(ValueError, match="active speaker"):
        compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())


# ---------------------------------------------------------------------------
# 6. Safe roster has two characters, only one speaks -> both remain resolvable
# ---------------------------------------------------------------------------


def test_two_bound_characters_one_speaks_silent_one_not_falsely_absent() -> None:
    proposal = _proposal(dialogue_turns=(LLMDialogueTurn(order=1, speaker_key="c", text="I can go."),))
    spec = compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())
    assert spec.present_subject_keys == ("c",)
    assert spec.field_provenance["present_subject_keys"] == "BACKEND_COMPILER"
    assert _absent_character_labels(spec) == []


# ---------------------------------------------------------------------------
# 7. Arbitrary Character C/D fixture -> PASS (this entire file uses only
#    Character C/D -- no Luca/Alberto anywhere; a dedicated assertion here
#    just documents the intent explicitly).
# ---------------------------------------------------------------------------


def test_arbitrary_generic_characters_no_hardcoding() -> None:
    import inspect

    from h3_studio.planning import h3_execution_prompt

    source = inspect.getsource(h3_execution_prompt._absent_character_labels) + inspect.getsource(
        h3_execution_prompt._present_subject_keys_was_backend_inferred
    )
    assert "luca" not in source.lower()
    assert "alberto" not in source.lower()


# ---------------------------------------------------------------------------
# 8. Case-normalized known name resolution remains stable
# ---------------------------------------------------------------------------


def test_case_insensitive_known_name_leak_detection_stable_for_explicit_narrowing() -> None:
    """Regression: the pre-existing whole-word, case-insensitive matching in
    ``_reject_absent_character_identity_leak`` is untouched by this fix --
    confirm it still fires identically regardless of case when the narrowing
    is EXPLICIT (not backend-inferred)."""
    spec = _plain_spec(story_intent="CHARACTER D has not arrived yet.")
    with pytest.raises(H3PromptCompilationError) as exc:
        project_h3_execution_prompt(spec, speaker_audio_tags={})
    assert exc.value.code == "ABSENT_CHARACTER_IDENTITY_LEAK_IN_DRAMATIC_OBJECTIVE"


# ---------------------------------------------------------------------------
# 9. Rejected Candidate can never become character authority (structural)
# ---------------------------------------------------------------------------


def test_no_candidate_or_session_authority_consumed_by_presence_resolution() -> None:
    import inspect

    from h3_studio.planning import h3_execution_prompt

    sig_a = inspect.signature(h3_execution_prompt._absent_character_labels)
    sig_b = inspect.signature(h3_execution_prompt._present_subject_keys_was_backend_inferred)
    for sig in (sig_a, sig_b):
        assert list(sig.parameters) == ["spec"]


# ---------------------------------------------------------------------------
# 10. Expected ending is never used as observed current presence (structural)
# ---------------------------------------------------------------------------


def test_expected_ending_not_consulted_for_presence_resolution() -> None:
    import inspect

    from h3_studio.planning import h3_execution_prompt

    source = inspect.getsource(h3_execution_prompt._absent_character_labels) + inspect.getsource(
        h3_execution_prompt._present_subject_keys_was_backend_inferred
    )
    assert "planned_ending_state" not in source
    assert "character_states" not in source
    assert "actual_ending_state" not in source


# ---------------------------------------------------------------------------
# 11. Position independence: binding declaration order must not matter
# ---------------------------------------------------------------------------


def test_position_independent_binding_order_does_not_affect_resolution() -> None:
    spec_forward = _executable_spec(bindings=(CHAR_C, CHAR_D))
    spec_reversed = _executable_spec(bindings=(CHAR_D, CHAR_C), present_subject_keys=("c",))
    assert _absent_character_labels(spec_forward) == _absent_character_labels(spec_reversed) == []


# ---------------------------------------------------------------------------
# 12. Genuinely, explicitly absent character still blocks (no regression)
# ---------------------------------------------------------------------------


def test_true_absent_character_explicit_narrowing_still_blocks() -> None:
    spec = _plain_spec(story_intent="Character C is alone; Character D has not arrived yet.")
    with pytest.raises(H3PromptCompilationError) as exc:
        project_h3_execution_prompt(spec, speaker_audio_tags={})
    assert exc.value.code == "ABSENT_CHARACTER_IDENTITY_LEAK_IN_DRAMATIC_OBJECTIVE"


def test_true_absent_character_still_blocks_via_original_f14gr_fixture() -> None:
    """Reproduces test_lf2_r4t_f14g_semantic_coverage.py's own positive
    guard test (A/B fixture) directly here as an explicit cross-check that
    this fix does not weaken it."""
    a = SpeakerBinding(speaker_key="a", subject_index=1, character_label="Character A", audio_slot_index=1)
    b = SpeakerBinding(speaker_key="b", subject_index=2, character_label="Character B", audio_slot_index=2)
    spec = ClipSpec.model_validate(
        {
            "purpose": "advance the plan", "story_intent": "Character A is alone; Character B has not arrived yet.",
            "style": "cinematic, late golden hour", "continuity": "continue the same authorized visual moment",
            "camera": "medium shot, minimal drift", "actions": "The subjects hold their positions.",
            "audio": "Harbor water and a soft sea breeze.", "ending_state": "The scene holds.",
            "bindings": (a, b), "present_subject_keys": ("a",),
        }
    )
    with pytest.raises(H3PromptCompilationError) as exc:
        project_h3_execution_prompt(spec, speaker_audio_tags={})
    assert exc.value.code == "ABSENT_CHARACTER_IDENTITY_LEAK_IN_DRAMATIC_OBJECTIVE"


# ---------------------------------------------------------------------------
# 13. B2 failure shape regression (NOT a replay of the lost exact ClipSpec)
# ---------------------------------------------------------------------------


def test_b2_failure_shape_regression() -> None:
    """B2_FAILURE_SHAPE_REGRESSION -- not EXACT_FAILED_CLIPSPEC_REPLAY. The
    real B2 ClipSpec was never persisted (see B2-R1A diagnostic); this
    reconstructs the minimal EQUIVALENT shape end-to-end through the real
    compile_llm_proposal -> project_h3_execution_prompt path: two bound
    characters, exactly one active dialogue speaker, the second (silent)
    character named only in story_intent prose, present_subject_keys left
    unset by the proposal (mirroring the system prompt's own documented
    'leave it empty' guidance)."""
    proposal = _proposal(
        story_intent="Character D's smile returns to its warm baseline while Character C keeps talking.",
        dialogue_turns=(LLMDialogueTurn(order=1, speaker_key="c", text="I can't wait to tell you everything."),),
    )
    spec = compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())
    assert spec.present_subject_keys == ("c",)
    assert spec.field_provenance["present_subject_keys"] == "BACKEND_COMPILER"
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"c": "<Audio 1>"})
    assert "Character D" in result.sections["detailed_description"]
