"""LF2-R4T-F14-G/G-R -- deterministic H3 prompt semantic coverage auditor tests.

Covers: requirement-level derivation, healthy-case VERIFIED_DETERMINISTIC
rows, the required mutation classes (each mutates the DESTINATION only,
never the source authority -- per the binding correction's mutation-test
rule), the false-positive matrix (legitimate absences must never block),
the canonical-entry rejected-Candidate negative test, the DialogueArc
segment field-propagation audit (including the closed performance_intent/
subtext/relationship_delta_target gaps and the general blocking predicate),
and round-trip/semantic-hash stability.
"""

from __future__ import annotations

from h3_studio.domain.enums import SpeechDeliveryIntent
from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.h3_prompt_semantic_coverage import (
    H3PromptSemanticCoverageReport,
    RequirementLevel,
    VerificationStatus,
    evaluate_dialogue_arc_segment_coverage,
    evaluate_h3_prompt_semantic_coverage,
)
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.director import ShotIntent
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding

A = SpeakerBinding(speaker_key="a", subject_index=1, character_label="Character A", picture_slot_indexes=(1,), audio_slot_index=1)
B = SpeakerBinding(speaker_key="b", subject_index=2, character_label="Character B", picture_slot_indexes=(2,), audio_slot_index=2)

_VOICE_OK = {"schema_version": "r4s-v1", "valid": True, "required_primary_voice_references": 1, "bindings": []}
_REFERENCE_OK = {"schema_version": "r4t-f4-v1", "valid": True, "errors": [], "picture_bindings": [], "audio_bindings": []}


def _spec(**overrides: object) -> ClipSpec:
    payload = {
        "purpose": "advance the plan", "story_intent": "Continue the scene.",
        "style": "cinematic, late golden hour", "continuity": "continue the same authorized visual moment",
        "camera": "medium shot, minimal drift", "actions": "The subjects hold their positions.",
        "audio": "Harbor water and a soft sea breeze.", "ending_state": "The scene holds.",
        "bindings": (A, B), "present_subject_keys": ("a", "b"),
    }
    payload.update(overrides)
    return ClipSpec.model_validate(payload)


def _row_by_key(report: H3PromptSemanticCoverageReport, key: str):
    matches = [r for r in report.rows if r.obligation_key == key]
    assert len(matches) == 1, f"expected exactly one row for {key}, found {len(matches)}"
    return matches[0]


# ---------------------------------------------------------------------------
# Healthy cases
# ---------------------------------------------------------------------------


def test_healthy_two_speaker_dialogue_is_fully_verified() -> None:
    spec = _spec(dialogue_turns=(
        DialogueTurn(order=1, speaker_key="a", text="Go ahead."),
        DialogueTurn(order=2, speaker_key="b", text="On my way."),
    ))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>", "b": "<Audio 2>"})
    report = evaluate_h3_prompt_semantic_coverage(
        spec, result, speaker_voice_authority=_VOICE_OK, reference_authority=_REFERENCE_OK,
    )
    assert report.required_missing_rows == ()
    for key in (
        "PRESENT_SUBJECTS", "SCHEDULED_DRAMATIC_OBJECTIVE", "ACTIONS_PERFORMANCE", "CAMERA_FRAMING",
        "DIALOGUE_EXACT_SEGMENT", "DIALOGUE_ORDER", "SPEAKER_DIALOGUE_ASSOCIATION",
        "SPEAKER_VOICE_MOUTH_IDENTITY", "CONTINUITY_ENDING_STATE", "CONTINUITY_AUTHORED_INSTRUCTION",
        "EXPECTED_ENDING_HANDOFF", "AMBIENCE_FOLEY", "LISTENER_MOUTH_BEHAVIOR", "SPEAKER_HANDOFF_SEMANTIC",
        "REFERENCE_VOICE_ROLES",
    ):
        row = _row_by_key(report, key)
        assert row.status == VerificationStatus.VERIFIED_DETERMINISTIC, (key, row.detail)
    assert report.blocking_rows == ()
    # SPEECH-mode Clip -> the SILENT-only contract obligation is N/A here.
    assert _row_by_key(report, "NO_DIALOGUE_SILENCE_CONTRACT").requirement == RequirementLevel.NOT_APPLICABLE


def test_camera_framing_verified_via_resolved_director_prose_not_raw_spec_camera() -> None:
    """LF2-R4T-F15-G: h3_execution_prompt.py now resolves ONE camera
    authority per Clip -- director_prose(spec.shot_intent, ...) supersedes
    the raw spec.camera field whenever ShotIntent data exists, so
    spec.camera itself deliberately never reaches detailed_description in
    that case. CAMERA_FRAMING must still verify (via the resolved
    authority), not report MISSING merely because the raw advisory field
    was correctly omitted."""
    spec = _spec(
        camera="a completely different unused raw camera phrase",
        shot_intent=ShotIntent(
            shot_purpose="COVERAGE",
            start_framing="a medium two-shot of both subjects",
            end_framing="a medium two-shot of both subjects",
        ),
    )
    result = project_h3_execution_prompt(spec)
    assert spec.camera not in result.text
    report = evaluate_h3_prompt_semantic_coverage(
        spec, result, speaker_voice_authority=_VOICE_OK, reference_authority=_REFERENCE_OK,
    )
    row = _row_by_key(report, "CAMERA_FRAMING")
    assert row.status == VerificationStatus.VERIFIED_DETERMINISTIC
    assert report.required_missing_rows == ()


def test_healthy_silent_clip_is_fully_verified_and_dialogue_not_applicable() -> None:
    spec = _spec(present_subject_keys=("a",), bindings=(A,))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    report = evaluate_h3_prompt_semantic_coverage(
        spec, result, speaker_voice_authority=_VOICE_OK, reference_authority=_REFERENCE_OK,
    )
    assert report.required_missing_rows == ()
    assert _row_by_key(report, "DIALOGUE_EXACT_SEGMENT").requirement == RequirementLevel.NOT_APPLICABLE
    assert _row_by_key(report, "NO_DIALOGUE_SILENCE_CONTRACT").status == VerificationStatus.VERIFIED_DETERMINISTIC
    assert _row_by_key(report, "SCHEDULED_DRAMATIC_OBJECTIVE").status == VerificationStatus.VERIFIED_DETERMINISTIC
    assert _row_by_key(report, "CONTINUITY_AUTHORED_INSTRUCTION").status == VerificationStatus.VERIFIED_DETERMINISTIC


def test_bystander_listener_mouth_behavior_is_required_and_verified() -> None:
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Stay close."),))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    row = _row_by_key(report, "LISTENER_MOUTH_BEHAVIOR")
    assert row.requirement == RequirementLevel.REQUIRED
    assert row.status == VerificationStatus.VERIFIED_DETERMINISTIC


def test_a_to_b_to_a_multi_speaker_gets_listener_and_handoff_rules() -> None:
    """LF2-R4T-F14-G-R: a listener who ALSO speaks later in the Clip must
    still be protected mid-turn -- G's bystander-only fix missed this."""
    spec = _spec(dialogue_turns=(
        DialogueTurn(order=1, speaker_key="a", text="First."),
        DialogueTurn(order=2, speaker_key="b", text="Second."),
        DialogueTurn(order=3, speaker_key="a", text="Third."),
    ))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>", "b": "<Audio 2>"})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "LISTENER_MOUTH_BEHAVIOR").status == VerificationStatus.VERIFIED_DETERMINISTIC
    assert _row_by_key(report, "SPEAKER_HANDOFF_SEMANTIC").status == VerificationStatus.VERIFIED_DETERMINISTIC


def test_same_speaker_continuation_has_no_fake_handoff() -> None:
    spec = _spec(present_subject_keys=("a",), bindings=(A,), dialogue_turns=(
        DialogueTurn(order=1, speaker_key="a", text="I keep going."),
    ))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "SPEAKER_HANDOFF_SEMANTIC").requirement == RequirementLevel.NOT_APPLICABLE


def test_environment_authority_verified_when_supplied() -> None:
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Go ahead."),))
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags={"a": "<Audio 1>"}, environment_authority={"time_of_day": "storm-lit dusk"},
    )
    report = evaluate_h3_prompt_semantic_coverage(spec, result, environment_authority={"time_of_day": "storm-lit dusk"})
    assert _row_by_key(report, "ENVIRONMENT_TEMPORAL_AUTHORITY").status == VerificationStatus.VERIFIED_DETERMINISTIC


def test_intentional_vocal_event_content_and_sole_owner_binding_verified() -> None:
    spec = _spec(present_subject_keys=("a",), bindings=(A,), intentional_vocal_events=("a sharp gasp",))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "INTENTIONAL_VOCAL_EVENTS").status == VerificationStatus.VERIFIED_DETERMINISTIC
    assert _row_by_key(report, "INTENTIONAL_VOCAL_EVENT_OWNER_BINDING").status == VerificationStatus.VERIFIED_DETERMINISTIC


def test_intentional_vocal_event_ambiguous_multi_subject_owner_blocks() -> None:
    """LF2-R4T-F14-G-R sec.15: with more than one present Subject and no
    explicit speaker identity on the event, ownership is unresolved HARD
    ambiguity -- must not guess, must block."""
    spec = _spec(intentional_vocal_events=("a sharp gasp",))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    row = _row_by_key(report, "INTENTIONAL_VOCAL_EVENT_OWNER_BINDING")
    assert row.status == VerificationStatus.MISSING
    assert row in report.blocking_rows


def test_music_intent_always_not_applicable() -> None:
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "MUSIC_INTENT").requirement == RequirementLevel.NOT_APPLICABLE


def test_scheduled_dramatic_objective_verified_when_text_reaches_prompt() -> None:
    spec = _spec(purpose="reveal a hidden fear", story_intent="The truth comes out at last.")
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    assert "reveal a hidden fear" in result.sections["detailed_description"]
    assert "The truth comes out at last." in result.sections["detailed_description"]
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "SCHEDULED_DRAMATIC_OBJECTIVE").status == VerificationStatus.VERIFIED_DETERMINISTIC


def test_absent_character_identity_leak_guard_rejects_compile() -> None:
    """LF2-R4T-F14-G-R: embedding purpose/story_intent verbatim can leak a
    bound-but-absent character's identity -- must raise, not silently embed."""
    from h3_studio.planning.h3_execution_prompt import H3PromptCompilationError

    spec = _spec(
        present_subject_keys=("a",),
        story_intent="Character A is alone; Character B has not arrived yet.",
    )
    try:
        project_h3_execution_prompt(spec, speaker_audio_tags={})
        raise AssertionError("expected H3PromptCompilationError for absent-character leak")
    except H3PromptCompilationError as exc:
        assert exc.code == "ABSENT_CHARACTER_IDENTITY_LEAK_IN_DRAMATIC_OBJECTIVE"


# ---------------------------------------------------------------------------
# Populated-nullable-field rule: a nullable Pydantic field being present must
# NOT be silently reclassified OPTIONAL without documented architectural
# basis -- and must NEVER be reported as "reached the prompt" when it did not.
# This applies to a standalone Clip's OWN top-level fields -- durable
# DialogueArc segment fields are architecturally different (see below).
# ---------------------------------------------------------------------------


def test_populated_narrative_annotation_field_is_never_falsely_verified_as_in_prompt() -> None:
    spec = _spec(subtext="She is lying about the map.")
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    assert "lying about the map" not in result.text  # confirms the real compiler gap exists
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    row = _row_by_key(report, "NARRATIVE_ANNOTATION.subtext")
    assert row.requirement == RequirementLevel.OPTIONAL
    assert row.destination_section is None  # never claims a false destination
    assert row.status != VerificationStatus.VERIFIED_DETERMINISTIC or "no prompt-section destination" in row.detail
    # OPTIONAL rows never block regardless of status.
    assert row not in report.blocking_rows


def test_absent_narrative_annotation_field_is_not_applicable() -> None:
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "NARRATIVE_ANNOTATION.emotional_goal").requirement == RequirementLevel.NOT_APPLICABLE


# ---------------------------------------------------------------------------
# Mutation tests: build valid source authority, compile normally, then
# mutate ONLY the compiled prompt text (the destination), never the source
# ClipSpec -- proving the auditor detects a missing/wrong DESTINATION, not
# merely a source/destination mismatch it could get right by accident.
# ---------------------------------------------------------------------------


def _healthy_two_speaker():
    spec = _spec(dialogue_turns=(
        DialogueTurn(order=1, speaker_key="a", text="Go ahead."),
        DialogueTurn(order=2, speaker_key="b", text="On my way."),
    ))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>", "b": "<Audio 2>"})
    return spec, result


def test_mutation_missing_present_subject_detected() -> None:
    spec, result = _healthy_two_speaker()
    mutated_sections = dict(result.sections)
    mutated_sections["subject_definitions"] = "<Subject 1> is Character A from <Picture 1>."  # drop Subject 2
    mutated = result.model_copy(update={
        "sections": mutated_sections,
        "text": "\n\n".join(f"{k}:\n{v}" for k, v in mutated_sections.items()),
    })
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated)
    row = _row_by_key(report, "PRESENT_SUBJECTS")
    assert row.status == VerificationStatus.MISSING
    assert row in report.blocking_rows


def test_mutation_missing_dialogue_turn_detected() -> None:
    spec, result = _healthy_two_speaker()
    mutated_sections = dict(result.sections)
    mutated_sections["detailed_description"] = mutated_sections["detailed_description"].replace(
        "<d>[English] On my way.</d>", ""
    )
    mutated = result.model_copy(update={"sections": mutated_sections})
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated)
    assert _row_by_key(report, "DIALOGUE_EXACT_SEGMENT").status == VerificationStatus.MISSING


def test_mutation_modified_exact_dialogue_text_detected() -> None:
    spec, result = _healthy_two_speaker()
    mutated_sections = dict(result.sections)
    mutated_sections["detailed_description"] = mutated_sections["detailed_description"].replace(
        "<d>[English] On my way.</d>", "<d>[English] On my way now.</d>"
    )
    mutated = result.model_copy(update={"sections": mutated_sections})
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated)
    assert _row_by_key(report, "DIALOGUE_EXACT_SEGMENT").status == VerificationStatus.MISSING


def test_mutation_speaker_swap_detected_even_though_all_text_present() -> None:
    """Bad detector: 'Subject A exists, Audio 1 exists, therefore pass.' This
    proves the auditor checks association (speaker immediately precedes
    their own line), not mere independent substring presence."""
    spec, result = _healthy_two_speaker()
    mutated_sections = dict(result.sections)
    original = mutated_sections["detailed_description"]
    # swap which Subject token appears immediately before each dialogue tag.
    swapped = original.replace(
        "<Subject 1> (S1) <Audio 1> says: <d>[English] Go ahead.</d>",
        "<Subject 2> (S2) <Audio 2> says: <d>[English] Go ahead.</d>",
    ).replace(
        "<Subject 2> (S2) <Audio 2> says: <d>[English] On my way.</d>",
        "<Subject 1> (S1) <Audio 1> says: <d>[English] On my way.</d>",
    )
    assert swapped != original
    mutated = result.model_copy(update={"sections": mutated_sections | {"detailed_description": swapped}})
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated)
    assert _row_by_key(report, "SPEAKER_DIALOGUE_ASSOCIATION").status == VerificationStatus.MISSING


def test_mutation_speech_injected_into_silent_prompt_detected() -> None:
    spec = _spec(present_subject_keys=("a",), bindings=(A,))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    assert result.mode == "SILENT"
    mutated_sections = dict(result.sections)
    mutated_sections["detailed_description"] += " <Subject 1> (S1) says: <d>[English] Injected line.</d>"
    mutated = result.model_copy(update={"sections": mutated_sections})
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated)
    assert _row_by_key(report, "NO_DIALOGUE_SILENCE_CONTRACT").status == VerificationStatus.MISSING


def test_mutation_listener_lock_removed_detected() -> None:
    spec = _spec(dialogue_turns=(
        DialogueTurn(order=1, speaker_key="a", text="First."),
        DialogueTurn(order=2, speaker_key="b", text="Second."),
    ))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>", "b": "<Audio 2>"})
    mutated_sections = dict(result.sections)
    mutated_sections["detailed_description"] = mutated_sections["detailed_description"].replace(
        "During each spoken turn, only the active Subject named immediately before that turn's "
        "<d> line articulates speech; every other present Subject keeps their lips fully closed and "
        "does not form speech syllables, though they may react physically.",
        "",
    )
    mutated = result.model_copy(update={"sections": mutated_sections})
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated)
    assert _row_by_key(report, "LISTENER_MOUTH_BEHAVIOR").status == VerificationStatus.MISSING


def test_mutation_handoff_rule_removed_detected() -> None:
    spec, result = _healthy_two_speaker()
    mutated_sections = dict(result.sections)
    mutated_sections["detailed_description"] = mutated_sections["detailed_description"].replace(
        " When a different Subject becomes the active speaker, the previous speaker's mouth closes "
        "before the new speaker begins.",
        "",
    )
    mutated = result.model_copy(update={"sections": mutated_sections})
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated)
    assert _row_by_key(report, "SPEAKER_HANDOFF_SEMANTIC").status == VerificationStatus.MISSING


def test_mutation_environment_authority_omission_detected() -> None:
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Go ahead."),))
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags={"a": "<Audio 1>"}, environment_authority={"time_of_day": "storm-lit dusk"},
    )
    mutated_sections = dict(result.sections)
    mutated_sections["detailed_description"] = mutated_sections["detailed_description"].replace(
        "time of day: storm-lit dusk.", ""
    )
    mutated = result.model_copy(update={"sections": mutated_sections})
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated, environment_authority={"time_of_day": "storm-lit dusk"})
    assert _row_by_key(report, "ENVIRONMENT_TEMPORAL_AUTHORITY").status == VerificationStatus.MISSING


def test_mutation_intentional_vocal_event_omission_detected() -> None:
    spec = _spec(present_subject_keys=("a",), bindings=(A,), intentional_vocal_events=("a sharp gasp",))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    mutated_sections = dict(result.sections)
    mutated_sections["overall_soundscape"] = mutated_sections["overall_soundscape"].replace(
        " Distinct nonverbal vocalizations occur: a sharp gasp.", ""
    )
    mutated = result.model_copy(update={"sections": mutated_sections})
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated)
    assert _row_by_key(report, "INTENTIONAL_VOCAL_EVENTS").status == VerificationStatus.MISSING


def test_mutation_continuity_instruction_omission_detected() -> None:
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    mutated_sections = dict(result.sections)
    mutated_sections["retention_analysis"] = mutated_sections["retention_analysis"].replace(
        "\nAdditional authored continuity: continue the same authorized visual moment", ""
    )
    mutated = result.model_copy(update={"sections": mutated_sections})
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated)
    assert _row_by_key(report, "CONTINUITY_AUTHORED_INSTRUCTION").status == VerificationStatus.MISSING


def test_mutation_dramatic_objective_omission_detected() -> None:
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    mutated_sections = dict(result.sections)
    mutated_sections["detailed_description"] = mutated_sections["detailed_description"].replace(
        "Dramatic objective: advance the plan Continue the scene.\n", ""
    )
    mutated = result.model_copy(update={"sections": mutated_sections})
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated)
    assert _row_by_key(report, "SCHEDULED_DRAMATIC_OBJECTIVE").status == VerificationStatus.MISSING


def test_mutation_reference_authority_swap_detected() -> None:
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Go ahead."),))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    broken_reference = {**_REFERENCE_OK, "valid": False, "errors": ["REFERENCE_AUTHORITY_PARITY: swapped"]}
    report = evaluate_h3_prompt_semantic_coverage(
        spec, result, speaker_voice_authority=_VOICE_OK, reference_authority=broken_reference,
    )
    row = _row_by_key(report, "REFERENCE_VOICE_ROLES")
    assert row.status == VerificationStatus.MISSING
    assert row in report.blocking_rows


def test_mutation_voice_authority_swap_detected() -> None:
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Go ahead."),))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    broken_voice = {**_VOICE_OK, "valid": False}
    report = evaluate_h3_prompt_semantic_coverage(
        spec, result, speaker_voice_authority=broken_voice, reference_authority=_REFERENCE_OK,
    )
    assert _row_by_key(report, "REFERENCE_VOICE_ROLES").status == VerificationStatus.MISSING


def test_previous_approved_ending_verified_via_resolved_whitelist_projection() -> None:
    """LF2-R4T-F15-G real regression: h3_execution_prompt.py now projects
    the previous approved ending through a positive whitelist (SPEECH mode)
    instead of dumping every raw dict value verbatim -- this coverage row
    must check the RESOLVED projection that actually reached the prompt,
    not every raw field (several of which -- story_state, internal IDs --
    are now correctly excluded and must not be reported as "missing").
    This exact mismatch broke test_lf2_r4t_f14d2_arc_production.py and
    three other real end-to-end approval tests until this fix."""
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Go ahead."),))
    previous_ending = {
        "description": "Nova leans against the doorway.",
        "environment_state": {"time_of_day": "dusk"},
        "continuity_notes": "same continuous room",
        "story_state": {"purpose": "internal planner reasoning that must never reach H3"},
        "source_clip_id": "some-internal-id",
    }
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags={"a": "<Audio 1>"}, workflow_role="CONTINUE",
        previous_approved_ending=previous_ending,
    )
    report = evaluate_h3_prompt_semantic_coverage(
        spec, result, workflow_role="CONTINUE",
        actual_ending_authority={"source": "APPROVED_CANONICAL", "state": previous_ending},
    )
    row = _row_by_key(report, "PREVIOUS_APPROVED_ENDING")
    assert row.status == VerificationStatus.VERIFIED_DETERMINISTIC
    assert row not in report.blocking_rows


def test_mutation_rejected_candidate_ending_state_never_used_as_canonical_entry() -> None:
    """Approved Candidate A vs rejected sibling B: coverage must fail if the
    trace ever claims B's (rejected) ending was the canonical entry source,
    even though B's text may look perfectly plausible."""
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Go ahead."),))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"}, workflow_role="CONTINUE")
    # honest: this Clip's authority correctly says APPROVED_CANONICAL.
    honest_report = evaluate_h3_prompt_semantic_coverage(
        spec, result, workflow_role="CONTINUE",
        actual_ending_authority={"source": "APPROVED_CANONICAL", "state": {"ok": True}},
    )
    assert _row_by_key(honest_report, "CANONICAL_ENTRY_STATE").status == VerificationStatus.VERIFIED_DETERMINISTIC

    # mutated: authority was corrupted to point at a rejected/non-canonical source.
    corrupted_report = evaluate_h3_prompt_semantic_coverage(
        spec, result, workflow_role="CONTINUE",
        actual_ending_authority={"source": "REJECTED_CANDIDATE", "state": {"ok": True}},
    )
    assert _row_by_key(corrupted_report, "CANONICAL_ENTRY_STATE").status == VerificationStatus.MISSING


# ---------------------------------------------------------------------------
# False positives: must never block a legitimate absence.
# ---------------------------------------------------------------------------


def test_false_positive_start_clip_lacking_canonical_entry_never_blocks() -> None:
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={}, workflow_role="START")
    report = evaluate_h3_prompt_semantic_coverage(spec, result, workflow_role="START")
    row = _row_by_key(report, "CANONICAL_ENTRY_STATE")
    assert row.requirement == RequirementLevel.NOT_APPLICABLE
    assert row.status == VerificationStatus.NOT_APPLICABLE
    assert row not in report.blocking_rows


def test_false_positive_no_dialogue_clip_lacking_dialogue_never_blocks() -> None:
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "DIALOGUE_EXACT_SEGMENT").status == VerificationStatus.NOT_APPLICABLE


def test_false_positive_music_free_clip_never_blocks() -> None:
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "MUSIC_INTENT").status == VerificationStatus.NOT_APPLICABLE


def test_false_positive_single_subject_no_listener_rule_never_blocks() -> None:
    spec = _spec(present_subject_keys=("a",), bindings=(A,), dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Ready."),))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "LISTENER_MOUTH_BEHAVIOR").status == VerificationStatus.NOT_APPLICABLE
    assert _row_by_key(report, "SPEAKER_HANDOFF_SEMANTIC").status == VerificationStatus.NOT_APPLICABLE


def test_false_positive_no_vocal_events_never_blocks() -> None:
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "INTENTIONAL_VOCAL_EVENTS").status == VerificationStatus.NOT_APPLICABLE
    assert _row_by_key(report, "INTENTIONAL_VOCAL_EVENT_OWNER_BINDING").requirement == RequirementLevel.NOT_APPLICABLE


def test_false_positive_no_dialogue_turn_delivery_never_blocks() -> None:
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Go ahead."),))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "DIALOGUE_TURN_DELIVERY").requirement == RequirementLevel.NOT_APPLICABLE


def test_false_positive_no_quality_gate_report_does_not_block_optional_annotations() -> None:
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    # SCHEDULED_DRAMATIC_OBJECTIVE no longer depends on quality_gate_report --
    # it is verified directly against the rendered prompt.
    assert _row_by_key(report, "SCHEDULED_DRAMATIC_OBJECTIVE").status == VerificationStatus.VERIFIED_DETERMINISTIC


# ---------------------------------------------------------------------------
# Per-turn delivery projection
# ---------------------------------------------------------------------------


def test_dialogue_turn_delivery_projected_and_verified() -> None:
    spec = _spec(dialogue_turns=(
        DialogueTurn(order=1, speaker_key="a", text="Go ahead.", delivery=("urgent", "quiet")),
    ))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    assert "(delivery: urgent, quiet) " in result.sections["detailed_description"]
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "DIALOGUE_TURN_DELIVERY").status == VerificationStatus.VERIFIED_DETERMINISTIC


def test_mutation_dialogue_turn_delivery_omission_detected() -> None:
    spec = _spec(dialogue_turns=(
        DialogueTurn(order=1, speaker_key="a", text="Go ahead.", delivery=("urgent",)),
    ))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    mutated_sections = dict(result.sections)
    mutated_sections["detailed_description"] = mutated_sections["detailed_description"].replace("(delivery: urgent) ", "")
    mutated = result.model_copy(update={"sections": mutated_sections})
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated)
    assert _row_by_key(report, "DIALOGUE_TURN_DELIVERY").status == VerificationStatus.MISSING


# ---------------------------------------------------------------------------
# T2-A: typed SpeechDeliveryIntent (rate authority, exclusive of legacy tags)
# ---------------------------------------------------------------------------


def test_typed_delivery_intent_renders_clean_prose_and_verifies() -> None:
    spec = _spec(dialogue_turns=(
        DialogueTurn(
            order=1, speaker_key="a", text="Go ahead.",
            delivery_intent=SpeechDeliveryIntent.SLOW_DELIBERATE,
        ),
    ))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    assert "(delivery: speaking slowly and deliberately) " in result.sections["detailed_description"]
    # Legacy tag-join phrasing must never appear for a typed-intent turn.
    assert "(delivery: SLOW_DELIBERATE) " not in result.sections["detailed_description"]
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    assert _row_by_key(report, "DIALOGUE_TURN_DELIVERY").status == VerificationStatus.VERIFIED_DETERMINISTIC


def test_typed_delivery_intent_strips_conflicting_legacy_rate_tag() -> None:
    # "fast" would imply a conflicting pace once a typed SLOW intent is set --
    # DialogueTurn's model validator deterministically strips it while
    # preserving the non-rate "warm" tag.
    turn = DialogueTurn(
        order=1, speaker_key="a", text="Go ahead.",
        delivery=("fast", "warm"), delivery_intent=SpeechDeliveryIntent.SLOW_DELIBERATE,
    )
    assert turn.delivery == ("warm",)


def test_typed_delivery_intent_omission_detected_by_mutation() -> None:
    spec = _spec(dialogue_turns=(
        DialogueTurn(
            order=1, speaker_key="a", text="Go ahead.",
            delivery_intent=SpeechDeliveryIntent.FAST_URGENT,
        ),
    ))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    mutated_sections = dict(result.sections)
    mutated_sections["detailed_description"] = mutated_sections["detailed_description"].replace(
        "(delivery: speaking this single line quickly and urgently, then stopping at once) ", ""
    )
    mutated = result.model_copy(update={"sections": mutated_sections})
    report = evaluate_h3_prompt_semantic_coverage(spec, mutated)
    assert _row_by_key(report, "DIALOGUE_TURN_DELIVERY").status == VerificationStatus.MISSING


# ---------------------------------------------------------------------------
# HUMAN_ADVISORY / open-gap counting and coverage-rate exclusions
# ---------------------------------------------------------------------------


def test_human_advisory_never_counted_as_verified_in_coverage_rate() -> None:
    spec = _spec(intentional_vocal_events=("a sharp gasp",))  # multi-subject -> owner binding ambiguous (MISSING, not NDV)
    result = project_h3_execution_prompt(spec, speaker_audio_tags={})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)
    rate = report.deterministic_required_coverage_rate
    assert rate is not None
    verifiable = [r for r in report.rows if r.requirement == RequirementLevel.REQUIRED and r.status != VerificationStatus.NOT_DETERMINISTICALLY_VERIFIABLE]
    assert rate == round(sum(1 for r in verifiable if r.status == VerificationStatus.VERIFIED_DETERMINISTIC) / len(verifiable), 4)


def test_hard_obligation_not_deterministically_verifiable_still_blocks() -> None:
    """LF2-R4T-F14-G-R sec.14: NOT_DETERMINISTICALLY_VERIFIABLE on a HARD
    obligation (here: REFERENCE_VOICE_ROLES, with no authority supplied)
    must block exactly like MISSING -- it is never an acceptable final
    green state for a hard identity/binding obligation."""
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Go ahead."),))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    report = evaluate_h3_prompt_semantic_coverage(spec, result)  # no reference/voice authority supplied
    row = _row_by_key(report, "REFERENCE_VOICE_ROLES")
    assert row.status == VerificationStatus.NOT_DETERMINISTICALLY_VERIFIABLE
    assert row in report.blocking_rows


# ---------------------------------------------------------------------------
# Round-trip / semantic hash stability
# ---------------------------------------------------------------------------


def test_semantic_hash_stable_round_trip_and_sensitive_to_change() -> None:
    spec, result = _healthy_two_speaker()
    report_a = evaluate_h3_prompt_semantic_coverage(spec, result, speaker_voice_authority=_VOICE_OK, reference_authority=_REFERENCE_OK)
    report_b = evaluate_h3_prompt_semantic_coverage(spec, result, speaker_voice_authority=_VOICE_OK, reference_authority=_REFERENCE_OK)
    assert report_a.coverage_semantic_sha256 == report_b.coverage_semantic_sha256
    assert report_a.source_spec_semantic_sha256 == report_b.source_spec_semantic_sha256
    assert report_a.speaker_voice_authority_sha256 == report_b.speaker_voice_authority_sha256
    assert report_a.reference_authority_sha256 == report_b.reference_authority_sha256

    dumped = report_a.model_dump(mode="json")
    reparsed = H3PromptSemanticCoverageReport.model_validate(dumped)
    assert reparsed.coverage_semantic_sha256 == report_a.coverage_semantic_sha256

    mutated_sections = dict(result.sections)
    mutated_sections["detailed_description"] = mutated_sections["detailed_description"].replace(
        "<d>[English] On my way.</d>", ""
    )
    changed_result = result.model_copy(update={"sections": mutated_sections})
    report_changed = evaluate_h3_prompt_semantic_coverage(spec, changed_result, speaker_voice_authority=_VOICE_OK, reference_authority=_REFERENCE_OK)
    assert report_changed.coverage_semantic_sha256 != report_a.coverage_semantic_sha256


def test_coverage_auditor_never_mutates_the_execution_result_it_is_given() -> None:
    spec, result = _healthy_two_speaker()
    before = result.model_dump(mode="json")
    evaluate_h3_prompt_semantic_coverage(spec, result)
    after = result.model_dump(mode="json")
    assert before == after


# ---------------------------------------------------------------------------
# DialogueArc segment field-propagation audit
# ---------------------------------------------------------------------------


def test_arc_segment_micro_objective_reaching_prompt_is_verified() -> None:
    segment = {"micro_objective": "Push through the tension."}
    rows = evaluate_dialogue_arc_segment_coverage(
        segment, materialized_purpose="Push through the tension.", materialized_story_intent="continue",
        materialized_actions="Character continues speaking.", materialized_camera="", materialized_ending_state="",
        is_silent_segment=False,
    )
    row = next(r for r in rows if r.obligation_key == "ARC_SEGMENT.micro_objective")
    assert row.status == VerificationStatus.VERIFIED_DETERMINISTIC


def test_arc_segment_micro_objective_lost_before_purpose_story_intent_is_detected() -> None:
    segment = {"micro_objective": "Push through the tension."}
    rows = evaluate_dialogue_arc_segment_coverage(
        segment, materialized_purpose="advance", materialized_story_intent="continue",  # micro_objective lost
        materialized_actions="Character continues speaking.", materialized_camera="", materialized_ending_state="",
        is_silent_segment=False,
    )
    row = next(r for r in rows if r.obligation_key == "ARC_SEGMENT.micro_objective")
    assert row.status == VerificationStatus.MISSING


def test_arc_segment_listener_behavior_ordinary_segment_now_covered() -> None:
    segment = {
        "micro_objective": "Push through the tension.", "camera_intent": "medium shot",
        "expected_handoff": "mid-sentence", "listener_behavior": "Alberto studies the map, saying nothing.",
    }
    rows = evaluate_dialogue_arc_segment_coverage(
        segment, materialized_purpose="Push through the tension.", materialized_story_intent="continue",
        materialized_actions="Character continues speaking. Alberto studies the map, saying nothing.",
        materialized_camera="medium shot", materialized_ending_state="mid-sentence", is_silent_segment=False,
    )
    listener_row = next(r for r in rows if r.obligation_key == "ARC_SEGMENT.listener_behavior")
    assert listener_row.status == VerificationStatus.VERIFIED_DETERMINISTIC


def test_arc_segment_listener_behavior_dropped_is_detected() -> None:
    segment = {"micro_objective": "x", "listener_behavior": "Alberto studies the map, saying nothing."}
    rows = evaluate_dialogue_arc_segment_coverage(
        segment, materialized_purpose="x", materialized_story_intent="",
        materialized_actions="Character continues speaking.",  # dropped -- not merged
        materialized_camera="", materialized_ending_state="", is_silent_segment=False,
    )
    listener_row = next(r for r in rows if r.obligation_key == "ARC_SEGMENT.listener_behavior")
    assert listener_row.status == VerificationStatus.MISSING


def test_arc_segment_performance_intent_now_projected_and_verified() -> None:
    """LF2-R4T-F14-G-R sec.3/19: architecture decision closes G's open gap
    -- performance_intent IS render-facing and must reach detailed_description
    via the merged actions/performance channel, for both spoken and silent
    segments."""
    segment = {"micro_objective": "x", "performance_intent": "A held breath, then a shaky exhale."}
    for is_silent in (True, False):
        rows = evaluate_dialogue_arc_segment_coverage(
            segment, materialized_purpose="x", materialized_story_intent="",
            materialized_actions="A held breath, then a shaky exhale." if is_silent
            else "Character continues speaking. A held breath, then a shaky exhale.",
            materialized_camera="", materialized_ending_state="", is_silent_segment=is_silent,
        )
        row = next(r for r in rows if r.obligation_key == "ARC_SEGMENT.performance_intent")
        assert row.status == VerificationStatus.VERIFIED_DETERMINISTIC, is_silent
        assert row.requirement == RequirementLevel.REQUIRED


def test_arc_segment_performance_intent_dropped_is_detected() -> None:
    segment = {"micro_objective": "x", "performance_intent": "A held breath, then a shaky exhale."}
    rows = evaluate_dialogue_arc_segment_coverage(
        segment, materialized_purpose="x", materialized_story_intent="",
        materialized_actions="Character continues speaking.",  # dropped
        materialized_camera="", materialized_ending_state="", is_silent_segment=True,
    )
    row = next(r for r in rows if r.obligation_key == "ARC_SEGMENT.performance_intent")
    assert row.status == VerificationStatus.MISSING
    assert row.status != VerificationStatus.REQUIRED_AUTHORITATIVE_SEMANTIC_WITH_NO_APPROVED_PROJECTION


def test_arc_segment_performance_intent_absent_is_not_applicable() -> None:
    segment = {"micro_objective": "x"}
    rows = evaluate_dialogue_arc_segment_coverage(
        segment, materialized_purpose="x", materialized_story_intent="",
        materialized_actions="Character continues speaking.", materialized_camera="", materialized_ending_state="",
        is_silent_segment=True,
    )
    row = next(r for r in rows if r.obligation_key == "ARC_SEGMENT.performance_intent")
    assert row.status == VerificationStatus.NOT_APPLICABLE


def test_arc_segment_subtext_and_relationship_delta_target_now_render_facing() -> None:
    """LF2-R4T-F14-G-R sec.5/6: durable-segment subtext/relationship_delta_target
    ARE render-facing (unlike a standalone Clip's own top-level fields)."""
    segment = {
        "micro_objective": "x", "subtext": "He does not believe her.",
        "relationship_delta_target": "trust erodes further.",
    }
    rows = evaluate_dialogue_arc_segment_coverage(
        segment, materialized_purpose="x", materialized_story_intent="",
        materialized_actions="Character continues speaking. He does not believe her. trust erodes further.",
        materialized_camera="", materialized_ending_state="", is_silent_segment=False,
    )
    subtext_row = next(r for r in rows if r.obligation_key == "ARC_SEGMENT.subtext")
    relationship_row = next(r for r in rows if r.obligation_key == "ARC_SEGMENT.relationship_delta_target")
    assert subtext_row.status == VerificationStatus.VERIFIED_DETERMINISTIC
    assert subtext_row.requirement == RequirementLevel.REQUIRED
    assert relationship_row.status == VerificationStatus.VERIFIED_DETERMINISTIC
    assert relationship_row.requirement == RequirementLevel.REQUIRED


def test_arc_segment_subtext_dropped_is_detected() -> None:
    segment = {"micro_objective": "x", "subtext": "He does not believe her."}
    rows = evaluate_dialogue_arc_segment_coverage(
        segment, materialized_purpose="x", materialized_story_intent="",
        materialized_actions="Character continues speaking.",  # dropped
        materialized_camera="", materialized_ending_state="", is_silent_segment=False,
    )
    row = next(r for r in rows if r.obligation_key == "ARC_SEGMENT.subtext")
    assert row.status == VerificationStatus.MISSING


# ---------------------------------------------------------------------------
# Merge helper composition (planning.py)
# ---------------------------------------------------------------------------


def test_merge_arc_segment_performance_direction_composes_all_four_fields_deduped() -> None:
    from h3_studio.api.routes.planning import _merge_arc_segment_performance_direction

    merged = _merge_arc_segment_performance_direction(
        base_actions="Character continues speaking.",
        listener_behavior="Alberto studies the map.",
        performance_intent="A held breath.",
        segment_subtext="He does not believe her.",
        relationship_delta_target="trust erodes further.",
        is_silent_segment=False,
    )
    assert "Character continues speaking." in merged
    assert "Alberto studies the map." in merged
    assert "A held breath." in merged
    assert "He does not believe her." in merged
    assert "trust erodes further." in merged


def test_merge_arc_segment_performance_direction_dedups_exact_repeat() -> None:
    from h3_studio.api.routes.planning import _merge_arc_segment_performance_direction

    merged = _merge_arc_segment_performance_direction(
        base_actions="Character continues speaking.",
        listener_behavior="A held breath.",
        performance_intent="A held breath.",  # exact duplicate
        segment_subtext="", relationship_delta_target="", is_silent_segment=False,
    )
    assert merged.count("A held breath.") == 1


def test_merge_arc_segment_performance_direction_silent_uses_composed_as_primary() -> None:
    from h3_studio.api.routes.planning import _merge_arc_segment_performance_direction

    merged = _merge_arc_segment_performance_direction(
        base_actions="Character continues speaking.",
        listener_behavior="Alberto studies the map.", performance_intent="", segment_subtext="",
        relationship_delta_target="", is_silent_segment=True,
    )
    assert merged == "Alberto studies the map."
    assert "Character continues speaking." not in merged
