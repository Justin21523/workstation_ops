"""LF2-R4T-F15-G-P2.1 -- official MiniMax H3 Ref2VA conformance fixtures.

Source: skills/h3-prompt-writing/references/ref-en.txt + base-en.txt,
MiniMax-AI/MiniMax-H3 @ 35491cdba2adfe62a510f725e8619f8e58783ea2 (see
docs/H3_OFFICIAL_REF2VA_PROMPT_CONTRACT.md).

Every fixture is produced from typed ClipSpec/SpeakerBinding/DialogueTurn
input through the REAL renderer (project_h3_execution_prompt) -- never a
hand-authored prompt string. Conformance is checked structurally via
H3PromptContractAudit's official_format_violations field, not by
string-diffing against a golden prompt (exact prose wording is expected to
vary).

Cases (D) and (E) are the critical ones: every real V1-V8 capture from the
P1 validation lab happened to have the backend's "s1" speaker vocalize
first, so none of them ever exercised the official rule that (Sx) is
assigned by actual vocal-event ORDER in the target video, not by backend
speaker_key digit.
"""

from __future__ import annotations

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.planning.h3_execution_prompt import (
    build_h3_speaker_token_map,
    project_h3_execution_prompt,
)
from h3_studio.planning.h3_prompt_contract_audit import build_h3_prompt_contract_audit
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.workflows.injector import ReferenceInjection

_S1_S2_BINDINGS = (
    SpeakerBinding(
        speaker_key="s1", subject_index=1, character_label="Luca",
        picture_slot_indexes=(1,), audio_slot_index=1,
    ),
    SpeakerBinding(
        speaker_key="s2", subject_index=2, character_label="Alberto",
        picture_slot_indexes=(2,), audio_slot_index=2,
    ),
)


def _references(*, s1_audio: bool = True, s2_audio: bool = True) -> tuple[ReferenceInjection, ...]:
    refs: list[ReferenceInjection] = [
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="luca.png", speaker_key="s1"),
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, input_path="alberto.png", speaker_key="s2"),
    ]
    if s1_audio:
        refs.append(ReferenceInjection(slot_kind=ReferenceSlotKind.AUDIO, slot_index=1, input_path="luca.wav", speaker_key="s1", is_primary_voice=True))
    if s2_audio:
        refs.append(ReferenceInjection(slot_kind=ReferenceSlotKind.AUDIO, slot_index=2, input_path="alberto.wav", speaker_key="s2", is_primary_voice=True))
    return tuple(refs)


def _spec(
    *,
    bindings: tuple[SpeakerBinding, ...] = _S1_S2_BINDINGS,
    dialogue_turns: tuple[DialogueTurn, ...] = (),
    actions: str = "Luca and Alberto stand together at the harbor rail.",
) -> ClipSpec:
    return ClipSpec(
        purpose="scene",
        story_intent="A quiet harbor moment.",
        style="cinematic, late golden hour",
        continuity="remain in the same harbor geography",
        camera="restrained medium two-shot, hold the composition steadily",
        actions=actions,
        audio="Harbor water and light wind.",
        ending_state="Both remain still.",
        bindings=bindings,
        dialogue_turns=dialogue_turns,
    )


def _compile(spec: ClipSpec, *, audio_tags: dict[str, str], speech_requirement: str = "OPTIONAL"):
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags=audio_tags, speech_requirement=speech_requirement
    )
    return result


def test_a_inline_source_picture_passes_without_standalone_picture_line() -> None:
    """(A) A Subject whose Picture is inline-source only -- no standalone
    '<Picture N> is...' line -- must PASS official conformance. The
    official rule permits citing a Picture only inside its Subject's
    definition when the image has no independent role."""
    single = (
        SpeakerBinding(
            speaker_key="s1", subject_index=1, character_label="Luca",
            picture_slot_indexes=(1,), audio_slot_index=1,
        ),
    )
    spec = _spec(bindings=single, actions="Luca stands quietly at the rail.")
    result = _compile(spec, audio_tags={})
    assert "<Picture 1> is" not in result.text  # no standalone definition line
    assert "<Picture 1>" in result.text  # inline citation inside Subject 1's definition
    audit = build_h3_prompt_contract_audit(
        spec, result, selected_references=(
            ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="luca.png", speaker_key="s1"),
        ),
    )
    assert "UNDEFINED_LABEL: <Picture 1> has no staged Picture reference" not in audit.official_format_violations


def test_b_single_active_voice_audio() -> None:
    """(B) One active voice Audio, one dialogue line."""
    single = (_S1_S2_BINDINGS[0],)
    spec = _spec(
        bindings=single,
        dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="Marco showed me the harbor."),),
    )
    audio_tags = {"s1": "<Audio 1>"}
    result = _compile(spec, audio_tags=audio_tags, speech_requirement="REQUIRED")
    audit = build_h3_prompt_contract_audit(
        spec, result, speech_requirement="REQUIRED",
        selected_references=_references(s2_audio=False),
        speaker_audio_tags=audio_tags,
        final_comfy_prompt_sha256=result.sha256,
    )
    assert audit.blocking_violations == ()
    assert audit.official_format_violations == ()


def test_c_a_to_b_speaker_order_matches_internal_order() -> None:
    """(C) A->B: internal s1 speaks first -- token map s1->S1, s2->S2."""
    spec = _spec(
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="s1", text="I finally told him the truth."),
            DialogueTurn(order=2, speaker_key="s2", text="That took real courage."),
        ),
    )
    tokens = build_h3_speaker_token_map(spec)
    assert tokens == {"s1": "(S1)", "s2": "(S2)"}
    audio_tags = {"s1": "<Audio 1>", "s2": "<Audio 2>"}
    result = _compile(spec, audio_tags=audio_tags, speech_requirement="REQUIRED")
    assert "<Subject 1> (S1)" in result.text
    assert "<Subject 2> (S2)" in result.text
    audit = build_h3_prompt_contract_audit(
        spec, result, speech_requirement="REQUIRED",
        selected_references=_references(), speaker_audio_tags=audio_tags,
        final_comfy_prompt_sha256=result.sha256,
    )
    assert audit.blocking_violations == ()
    assert audit.official_format_violations == ()


def test_d_b_to_a_speaker_order_is_target_local_not_backend_key() -> None:
    """(D) THE CRITICAL CASE. B->A: internal s2 speaks FIRST, s1 SECOND.

    Official rule (ref-en.txt SS5.4 / base-en.txt SS4.4): (Sx) is assigned
    by the order of actual vocal events in THIS target video, never by
    backend speaker_key. Expected: s2 -> (S1), s1 -> (S2) -- the OPPOSITE
    of what a naive speaker_key-digit derivation would produce.
    """
    spec = _spec(
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="s2", text="Why did you not tell me?"),
            DialogueTurn(order=2, speaker_key="s1", text="I was afraid you would blame yourself."),
        ),
    )
    tokens = build_h3_speaker_token_map(spec)
    assert tokens == {"s2": "(S1)", "s1": "(S2)"}, (
        "internal s2 spoke first in this target -- it must receive (S1), "
        "not (S2), regardless of its backend speaker_key digit"
    )
    audio_tags = {"s1": "<Audio 1>", "s2": "<Audio 2>"}
    result = _compile(spec, audio_tags=audio_tags, speech_requirement="REQUIRED")
    # Alberto (s2, subject_index 2) speaks first and must carry (S1).
    assert "<Subject 2> (S1)" in result.text
    # Luca (s1, subject_index 1) speaks second and must carry (S2).
    assert "<Subject 1> (S2)" in result.text
    # The subject_definitions voice-timbre cross-reference must use the
    # SAME target-local map, not the backend digit.
    assert "is the voice-timbre reference for <Subject 2> (S1)" in result.text
    assert "is the voice-timbre reference for <Subject 1> (S2)" in result.text
    audit = build_h3_prompt_contract_audit(
        spec, result, speech_requirement="REQUIRED",
        selected_references=_references(), speaker_audio_tags=audio_tags,
        final_comfy_prompt_sha256=result.sha256,
    )
    assert audit.blocking_violations == ()
    assert audit.official_format_violations == ()


def test_e_a_to_b_to_a_token_reused_not_reassigned() -> None:
    """(E) A->B->A: s1 speaks, then s2, then s1 again. The SAME (S1) token
    must be reused for s1's second turn -- assigned once, never
    reassigned."""
    spec = _spec(
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="s1", text="Why did you not tell me?"),
            DialogueTurn(order=2, speaker_key="s2", text="I was afraid you would blame yourself."),
            DialogueTurn(order=3, speaker_key="s1", text="I understand that now."),
        ),
    )
    tokens = build_h3_speaker_token_map(spec)
    assert tokens == {"s1": "(S1)", "s2": "(S2)"}
    audio_tags = {"s1": "<Audio 1>", "s2": "<Audio 2>"}
    result = _compile(spec, audio_tags=audio_tags, speech_requirement="REQUIRED")
    # One occurrence in subject_definitions' voice-timbre cross-reference,
    # plus one per dialogue turn by that speaker -- s1 speaks twice, s2 once.
    assert result.text.count("<Subject 1> (S1)") == 3, "s1's two turns must reuse the same (S1) token"
    assert result.text.count("<Subject 2> (S2)") == 2
    audit = build_h3_prompt_contract_audit(
        spec, result, speech_requirement="REQUIRED",
        selected_references=_references(), speaker_audio_tags=audio_tags,
        final_comfy_prompt_sha256=result.sha256,
    )
    assert audit.blocking_violations == ()
    assert audit.official_format_violations == ()
    assert audit.actual_exact_dialogue_occurrence_count == 3


def test_f_long_dialogue_continuation_segment() -> None:
    """(F) Long ordinary-dialogue continuation segment -- current segment
    contains only its OWN turn, not future segment text."""
    spec = _spec(
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="s1", text="First we walked the whole length of the harbor"),
        ),
    )
    audio_tags = {"s1": "<Audio 1>"}
    result = _compile(spec, audio_tags=audio_tags, speech_requirement="REQUIRED")
    audit = build_h3_prompt_contract_audit(
        spec, result, speech_requirement="REQUIRED",
        selected_references=_references(s2_audio=False), speaker_audio_tags=audio_tags,
        final_comfy_prompt_sha256=result.sha256,
    )
    assert audit.expected_turn_count == 1
    assert audit.blocking_violations == ()
    assert audit.official_format_violations == ()


def test_h_strict_no_dialogue() -> None:
    """(H) Strict NO_DIALOGUE: no active speaker tokens, no dialogue tags,
    no voice-reference Audio labels (none required since no one speaks)."""
    spec = _spec(actions="Luca and Alberto stand together, silent, watching the water.")
    result = _compile(spec, audio_tags={}, speech_requirement="FORBIDDEN")
    assert result.mode == "SILENT"
    assert "<d>" not in result.text
    assert "(S1)" not in result.text
    audit = build_h3_prompt_contract_audit(
        spec, result, speech_requirement="FORBIDDEN",
        selected_references=_references(s1_audio=False, s2_audio=False),
    )
    assert audit.blocking_violations == ()
    assert audit.official_format_violations == ()
