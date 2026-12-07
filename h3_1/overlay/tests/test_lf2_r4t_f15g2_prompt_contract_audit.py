"""LF2-R4T-F15-G-P2 -- H3PromptContractAudit.

One case per blocking-violation type, plus false-positive regressions for
the semantic speech-prose check, the internal-metadata WARN-vs-BLOCK
boundary, camera-authority-count-vs-sentence-count, and a clean two-speaker
(V3-shaped) case producing zero violations with prompt_parity PASS.
"""

from __future__ import annotations

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.h3_prompt_contract_audit import build_h3_prompt_contract_audit
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.workflows.injector import ReferenceInjection


def _two_char_bindings() -> tuple[SpeakerBinding, ...]:
    return (
        SpeakerBinding(
            speaker_key="s1", subject_index=1, character_label="Luca",
            picture_slot_indexes=(1,), audio_slot_index=1,
        ),
        SpeakerBinding(
            speaker_key="s2", subject_index=2, character_label="Alberto",
            picture_slot_indexes=(2,), audio_slot_index=2,
        ),
    )


def _two_char_references() -> tuple[ReferenceInjection, ...]:
    return (
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE, slot_index=1,
            input_path="luca.png", speaker_key="s1",
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE, slot_index=2,
            input_path="alberto.png", speaker_key="s2",
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO, slot_index=1,
            input_path="luca.wav", speaker_key="s1", is_primary_voice=True,
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO, slot_index=2,
            input_path="alberto.wav", speaker_key="s2", is_primary_voice=True,
        ),
    )


def _clean_two_turn_spec() -> ClipSpec:
    return ClipSpec(
        purpose="confide",
        story_intent="Luca confides in Alberto, who responds with support.",
        style="cinematic, late golden hour",
        continuity="remain in the same harbor geography",
        camera="restrained medium two-shot, hold the composition steadily",
        actions="Luca speaks first and closes his mouth; Alberto responds.",
        audio="Harbor water and light wind under the dialogue.",
        ending_state="Alberto finishes speaking; both remain still.",
        bindings=_two_char_bindings(),
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="s1", text="I finally told him the truth."),
            DialogueTurn(order=2, speaker_key="s2", text="That took real courage."),
        ),
    )


def _single_turn_spec(*, actions: str = "Luca turns toward Alberto and speaks.") -> ClipSpec:
    return ClipSpec(
        purpose="share",
        story_intent="Luca shares a discovery with Alberto.",
        style="cinematic, late golden hour",
        continuity="remain in the same harbor geography",
        camera="restrained medium two-shot, hold the composition steadily",
        actions=actions,
        audio="Harbor water and light wind under the dialogue.",
        ending_state="Luca finishes the line; both remain still.",
        bindings=_two_char_bindings(),
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="s1", text="Marco showed me the harbor."),
        ),
    )


def test_clean_two_speaker_prompt_has_zero_violations_and_parity_pass() -> None:
    spec = _clean_two_turn_spec()
    audio_tags = {"s1": "<Audio 1>", "s2": "<Audio 2>"}
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags=audio_tags, speech_requirement="REQUIRED"
    )
    audit = build_h3_prompt_contract_audit(
        spec, result,
        speech_requirement="REQUIRED",
        selected_references=_two_char_references(),
        speaker_audio_tags=audio_tags,
        final_comfy_prompt_sha256=result.sha256,
    )
    assert audit.blocking_violations == ()
    assert audit.official_format_violations == ()
    assert audit.prompt_parity == "PASS"
    assert audit.expected_turn_count == 2
    assert audit.actual_exact_dialogue_occurrence_count == 2
    assert audit.staged_audio_reference_count == 2
    assert audit.mapped_audio_reference_count == 2
    assert audit.unmapped_audio_references == ()


def test_says_colon_d_tag_grammar_is_not_flagged_as_speech_leak() -> None:
    """'<Subject 1> (S1) says: <d>...</d>' is legitimate attribution grammar
    and must never be flagged as unauthorized speech prose."""
    spec = _single_turn_spec()
    audio_tags = {"s1": "<Audio 1>"}
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags=audio_tags, speech_requirement="REQUIRED"
    )
    assert " says: <d>" in result.text
    audit = build_h3_prompt_contract_audit(
        spec, result, speech_requirement="REQUIRED", speaker_audio_tags=audio_tags,
    )
    assert audit.positive_speech_prose_outside_dialogue == ()
    assert "POSITIVE_SPEECH_PROSE_OUTSIDE_DIALOGUE" not in audit.warnings


def test_open_ended_speech_instruction_outside_dialogue_is_flagged() -> None:
    """An open-ended speech implication with no accompanying exact text in
    its own sentence must be a candidate violation."""
    from h3_studio.planning.h3_execution_prompt import H3ExecutionPromptResult

    fake_text = (
        "subject_definitions:\n<Subject 1> is Luca.\n\n"
        "summary:\nExecute the moment.\n\n"
        "retention_analysis:\nfully_preserved.\n\n"
        "detailed_description:\nLuca talks about school for a while. "
        "<Subject 1> (S1) says: <d>[English] Marco showed me the harbor.</d>\n\n"
        "overall_soundscape:\nHarbor water.\n\n"
        "non_diegetic_music:\nN/A"
    )
    spec = _single_turn_spec()
    result = H3ExecutionPromptResult(
        text=fake_text,
        sha256="a" * 64,
        mode="SPEECH",
        dialogue_sha256="b" * 64,
    )
    audit = build_h3_prompt_contract_audit(
        spec, result, speech_requirement="REQUIRED", speaker_audio_tags={"s1": "<Audio 1>"},
    )
    assert any("talks about school" in item for item in audit.positive_speech_prose_outside_dialogue)
    assert "POSITIVE_SPEECH_PROSE_OUTSIDE_DIALOGUE" in audit.warnings


def test_strong_internal_metadata_blocks_weak_hex_only_warns() -> None:
    from h3_studio.planning.h3_prompt_contract_audit import _scan_internal_metadata

    strong_text = "this establishes the required continuity for the scene."
    strong, _weak = _scan_internal_metadata(strong_text)
    assert strong

    weak_text = "the harbor rope measures 8f14e45fceea167a5a36 meters of length."
    strong2, weak2 = _scan_internal_metadata(weak_text)
    assert strong2 == ()
    assert weak2


def test_bare_hex_digest_without_hash_keyword_never_blocks() -> None:
    """Real regression: sha256(b'').hexdigest() reaching compiled continuity
    prose through legitimate media-checksum evidence, with no hash/ID
    keyword nearby, must WARN only -- not BLOCK a real production render."""
    from h3_studio.planning.h3_prompt_contract_audit import _scan_internal_metadata

    text = (
        "Preserve the authorized continuity and end state: reference "
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 "
        "remains valid."
    )
    strong, weak = _scan_internal_metadata(text)
    assert strong == ()
    assert weak


def test_hex_digest_with_hash_keyword_nearby_blocks() -> None:
    from h3_studio.planning.h3_prompt_contract_audit import _scan_internal_metadata

    text = (
        "internal note: sha256 checksum "
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 recorded."
    )
    strong, _weak = _scan_internal_metadata(text)
    assert strong


def test_camera_instruction_count_is_authority_count_not_sentence_count() -> None:
    """One resolved camera plan legitimately has START/MOVE/END clauses in
    one paragraph -- that must count as ONE authority, not three sentences."""
    spec = _single_turn_spec()
    audio_tags = {"s1": "<Audio 1>"}
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags=audio_tags, speech_requirement="REQUIRED"
    )
    audit = build_h3_prompt_contract_audit(
        spec, result, speech_requirement="REQUIRED", speaker_audio_tags=audio_tags,
    )
    assert audit.camera_instruction_count == 1
    assert audit.transition_instruction_count == 1


def test_prompt_parity_fails_on_mismatched_final_comfy_hash() -> None:
    spec = _single_turn_spec()
    audio_tags = {"s1": "<Audio 1>"}
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags=audio_tags, speech_requirement="REQUIRED"
    )
    audit = build_h3_prompt_contract_audit(
        spec, result, speech_requirement="REQUIRED", speaker_audio_tags=audio_tags,
        final_comfy_prompt_sha256="0" * 64,
    )
    assert audit.prompt_parity == "FAIL"
    assert "PROMPT_PARITY_MISMATCH" in audit.blocking_violations


def test_required_speech_zero_exact_dialogue_is_blocking() -> None:
    """Defense-in-depth: even if a malformed prompt were somehow passed in,
    the audit must independently notice zero dialogue occurrences under a
    REQUIRED contract."""
    from h3_studio.planning.h3_execution_prompt import H3ExecutionPromptResult

    spec = _single_turn_spec()
    fake_text = (
        "subject_definitions:\n<Subject 1> is Luca.\n\n"
        "summary:\nExecute the moment.\n\n"
        "retention_analysis:\nfully_preserved.\n\n"
        "detailed_description:\nLuca stands quietly.\n\n"
        "overall_soundscape:\nHarbor water.\n\n"
        "non_diegetic_music:\nN/A"
    )
    result = H3ExecutionPromptResult(
        text=fake_text, sha256="c" * 64, mode="SPEECH", dialogue_sha256="d" * 64,
    )
    audit = build_h3_prompt_contract_audit(
        spec, result, speech_requirement="REQUIRED", speaker_audio_tags={"s1": "<Audio 1>"},
    )
    assert "REQUIRED_SPEECH_ZERO_EXACT_DIALOGUE" in audit.blocking_violations
