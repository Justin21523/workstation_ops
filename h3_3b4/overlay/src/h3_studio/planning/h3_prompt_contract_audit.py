"""LF2-R4T-F15-G-P2: one structured, byte-verified pre-submission audit of
the final model-facing H3 prompt.

This module SYNTHESIZES existing validators
(``validate_resolved_execution_intent``, ``validate_dialogue_occurrences``)
rather than reimplementing them -- see ``h3_execution_prompt.py``. It adds
the checks that module does not perform: audio-reference role-mapping
completeness, internal-metadata/placeholder leak scanning, and byte-parity
between the compiler's output and the value ComfyUI actually received.

P2 root-cause finding (see docs/LF2-R4T-F15-G2-... report): tracing
``select_speaker_aware_references``/``resolve_effective_speaker_audio_tags``
(``production/speaker_binding.py``) end to end proved real production
ALREADY never injects an inactive speaker's audio reference into the H3
workflow -- ``build_candidate_generation_request`` filters
``request.references`` before it ever reaches
``WorkflowInjector.build``. The "unmapped audio reference" hazard visible
in the P1 validation lab's ``evidence.json`` was an artifact of that
script's own evidence-reporting code (it echoed its raw pre-filter
reference list, not what was actually injected), not a real production
defect. The checks below remain valuable as a forward-looking invariant
guard, not because a known defect currently trips them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from pydantic import BaseModel, ConfigDict

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.planning.h3_execution_prompt import (
    H3ExecutionPromptResult,
    ResolvedExecutionIntent,
    resolve_execution_intent,
    validate_dialogue_occurrences,
    validate_resolved_execution_intent,
)
from h3_studio.planning.schemas import ClipSpec
from h3_studio.workflows.injector import ReferenceInjection


class H3PromptContractAudit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    speech_requirement: str
    dialogue_mode: str
    expected_turn_count: int
    expected_dialogue_texts: tuple[str, ...] = ()
    actual_dialogue_tag_count: int
    actual_exact_dialogue_occurrence_count: int
    speaker_order: tuple[str, ...] = ()
    subject_to_speaker_mapping: dict[int, str] = {}
    speaker_to_voice_reference_mapping: dict[str, str] = {}
    staged_audio_reference_count: int
    mapped_audio_reference_count: int
    unmapped_audio_references: tuple[str, ...] = ()
    active_speakers: tuple[str, ...] = ()
    inactive_voice_references: tuple[str, ...] = ()
    positive_speech_prose_outside_dialogue: tuple[str, ...] = ()
    previous_ending_speech_leak: tuple[str, ...] = ()
    soundscape_speech_leak: tuple[str, ...] = ()
    camera_instruction_count: int
    transition_instruction_count: int
    internal_metadata_leak: tuple[str, ...] = ()
    internal_metadata_warnings: tuple[str, ...] = ()
    placeholder_prose_leak: tuple[str, ...] = ()
    compiler_h3_prompt_sha256: str
    final_comfy_h3_prompt_sha256: str | None = None
    prompt_parity: str = "PENDING"
    blocking_violations: tuple[str, ...] = ()
    # LF2-R4T-F15-G-P2 burn-in decision: the heuristic prose-leak scans
    # (speech-prose-outside-dialogue, internal-metadata, placeholder) found
    # two genuine but narrow false positives against real production
    # integration fixtures on their first real run (a bare test-fixture
    # checksum, and a raw dict repr leaking through _authority_text's
    # nested-value formatting) within minutes of being wired as a hard
    # gate. Recorded here as advisory findings -- worth fixing at the
    # source, not yet proven false-positive-free enough to block a real
    # render, mirroring this codebase's own established precedent for
    # H3_PROMPT_SEMANTIC_COVERAGE's PRE_BIND stage (candidate_adapter.py).
    # The objective/structural checks (dialogue count, prompt parity,
    # audio-reference mapping, contradiction gate) remain hard blocks in
    # `blocking_violations` -- only the heuristic prose scans move here.
    warnings: tuple[str, ...] = ()
    # LF2-R4T-F15-G-P2.1: official MiniMax H3 Ref2VA conformance findings
    # (section order/count, reference-label parity distinguishing an
    # independent definition from a valid inline-source citation, (Sx)
    # absent from retention_analysis, legal retention-relationship markers,
    # legal summary task-type prefix). Same burn-in posture as `warnings`
    # above -- new checks, kept advisory until proven against real
    # production fixtures.
    official_format_violations: tuple[str, ...] = ()

    @property
    def is_blocking(self) -> bool:
        return bool(self.blocking_violations)


# ---------------------------------------------------------------------------
# Speech-prose-outside-dialogue: semantic, not a naive keyword ban.
#
# "<Subject 1> (S1) <Audio 1> says: <d>[English] ...</d>" is valid grammar
# and must never flag. The prohibited condition is a speech verb whose
# sentence does NOT resolve to an actual <d> tag -- i.e. open-ended/
# unauthorized speech-content implication with no accompanying exact text
# ("talks about school for a while", "continues chatting", "explains
# several things", "keeps speaking excitedly").
# ---------------------------------------------------------------------------
_CONTENT_IMPLYING_VERB_RE = re.compile(
    r"\b(?:explains?|chats?|chatting|continues?\s+(?:speaking|talking|chatting)|"
    r"keeps?\s+(?:speaking|talking|chatting))\b",
    re.I,
)
_BARE_SPEECH_VERB_RE = re.compile(
    r"\b(?:speaks?|talks?|talking|speaking|says?|responds?|replies?|answers?|"
    r"whispers?|mutters?)\b",
    re.I,
)
_OPEN_ENDED_CONTENT_MARKER_RE = re.compile(
    r"\babout\b|\bfor\s+(?:a\s+)?(?:while|moment|bit|long\s+time)\b|"
    r"\bat\s+length\b|\bseveral\b|\bmany\s+things\b|\bon\s+and\s+on\b",
    re.I,
)
_SENTENCE_END_RE = re.compile(r"[.!?]")


def _find_positive_speech_prose_outside_dialogue(text: str) -> tuple[str, ...]:
    """Flag open-ended/unauthorized speech-content implication only.

    '<Subject 1> says: <d>...</d>' and bare intransitive scene-setup verbs
    ("Luca speaks first", "Alberto responds") describe WHO/WHETHER a turn
    occurs -- already governed by the actual dialogue-turn structure -- and
    must never flag. Only two conditions are genuine violations: (a) a
    content-implying verb (explains/chats/continues speaking...) whose own
    sentence has no <d> tag, or (b) ANY speech verb followed by an
    open-ended content marker ("about", "for a while", "at length"...) with
    no <d> tag in that sentence -- both assert unspecified additional
    speech content the model was never given exact words for.
    """
    violations: list[str] = []
    for pattern, always_flag in (
        (_CONTENT_IMPLYING_VERB_RE, True),
        (_BARE_SPEECH_VERB_RE, False),
    ):
        for match in pattern.finditer(text):
            end_match = _SENTENCE_END_RE.search(text, match.end())
            clause_end = end_match.end() if end_match else len(text)
            clause = text[match.start() : clause_end]
            if "<d>" in clause:
                continue
            if not always_flag and not _OPEN_ENDED_CONTENT_MARKER_RE.search(clause):
                continue
            violations.append(clause.strip())
    return tuple(dict.fromkeys(violations))


# ---------------------------------------------------------------------------
# Internal-metadata leak: strong evidence only hard-fails; a generic long
# hex/number token alone is a WARN, never a BLOCK.
#
# LF2-R4T-F15-G-P2 real finding: a bare `[0-9a-f]{64}` match alone is NOT
# reliable strong evidence -- a real production integration test
# (test_lf2_r4t_f14d2_arc_production.py) tripped this on
# sha256(b"").hexdigest() ("e3b0c4...") reaching compiled continuity prose
# through legitimate reference/media checksum evidence, with no internal-ID
# keyword anywhere nearby. A hex-looking token is now strong evidence only
# when a hash/ID-indicating keyword appears within a short window of it;
# otherwise it is demoted to the weak/WARN bucket, same as any other
# unlabeled long token.
# ---------------------------------------------------------------------------
_UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_HEX_DIGEST_RE = re.compile(r"\b[0-9a-f]{12,}\b", re.I)
_HASH_KEYWORD_RE = re.compile(
    r"\b(?:sha1|sha256|sha512|checksum|digest|hash|md5)\b", re.I
)
_STRUCTURAL_LEAK_RE = re.compile(
    r"\b(?:beat_id|scene_id|episode_id|production_command_id|candidate_id|clip_id|source_candidate_id|source_clip_id)\s*[:=]"
    r"|\{\s*['\"]\w+['\"]\s*:"  # serialized dict/JSON syntax leaking into prose
    r"|\b(?:character_states|evidence)\s*[:=]"
    r"|\bthis\s+(?:establishes|demonstrates|proves)\b"
    r"|\brequired\s+for\s+(?:the\s+)?beat\s+exit\b"
    r"|\bevent-\d+\b",
    re.I,
)
_MACRO_OPEN_ENDED_SPEECH_RE = re.compile(
    r"\bin\s+one\s+uninterrupted\s+breath\b"
    r"|\bspeaks?\s+continuously\b"
    r"|\bfinishes?\s+the\s+whole\s+line\b"
    r"|\bdelivers?\s+the\s+entire\s+(?:speech|monologue|line)\b"
    r"|\buninterrupted\s+monologue\b"
    r"|\brecounts?\s+the\s+whole\s+afternoon\b",
    re.I,
)
_KEYWORD_WINDOW = 24


def _scan_internal_metadata(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    strong: list[str] = [m.group(0) for m in _UUID_RE.finditer(text)]
    strong.extend(m.group(0) for m in _STRUCTURAL_LEAK_RE.finditer(text))
    weak: list[str] = []
    for match in _HEX_DIGEST_RE.finditer(text):
        if any(match.group(0) == item for item in strong):
            continue
        window_start = max(0, match.start() - _KEYWORD_WINDOW)
        window_end = min(len(text), match.end() + _KEYWORD_WINDOW)
        if _HASH_KEYWORD_RE.search(text[window_start:window_end]):
            strong.append(match.group(0))
        else:
            weak.append(match.group(0))
    strong_unique = tuple(dict.fromkeys(strong))
    weak_unique = tuple(dict.fromkeys(token for token in weak if token not in strong_unique))
    return strong_unique, weak_unique


_PLACEHOLDER_RE = re.compile(
    r"\bunspecified\s+\w+(?:\s+\w+){0,2}\b|\bTODO\b|\bTBD\b|\bplaceholder\b", re.I
)


def _scan_placeholder_prose(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(m.group(0) for m in _PLACEHOLDER_RE.finditer(text)))


def _speaker_key_by_audio_slot(spec: ClipSpec) -> dict[int, str]:
    return {binding.audio_slot_index: binding.speaker_key for binding in spec.bindings}


# ---------------------------------------------------------------------------
# Official MiniMax H3 Ref2VA conformance (LF2-R4T-F15-G-P2.1).
#
# Source: skills/h3-prompt-writing/references/ref-en.txt +
# .../base-en.txt, MiniMax-AI/MiniMax-H3 @ 35491cdba2adfe62a510f725e8619f8
# e58783ea2 (see docs/H3_OFFICIAL_REF2VA_PROMPT_CONTRACT.md). This extends
# H3PromptContractAudit rather than building a second parallel checker.
# ---------------------------------------------------------------------------
_REQUIRED_SECTION_ORDER: tuple[str, ...] = (
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
)
_VISIBLE_RETENTION_MARKERS = frozenset(
    {"fully_preserved", "partially_preserved", "attribute_transfer", "weak_reference"}
)
_AUDIO_RETENTION_MARKERS = frozenset(
    {"fully_copy", "partially_copy", "reference", "weak_reference"}
)
_SUMMARY_TASK_TYPES = (
    "keyframe completion",
    "reference generation",
    "video editing",
    "video continuation",
    "audio reuse",
    "audio reference",
)
_SUMMARY_PREFIX_RE = re.compile(r"^\[([^\]]+)\]")
_LABEL_REF_RE = re.compile(r"<(Subject|Picture|Video|Audio)\s+(\d+)>")
_SX_RE = re.compile(r"\(S\d+(?:\s*,\s*S\d+)*\)")


def _check_official_conformance(
    execution_result: H3ExecutionPromptResult,
    spec: ClipSpec,
    *,
    selected_references: Sequence[ReferenceInjection],
) -> tuple[str, ...]:
    violations: list[str] = []
    sections = execution_result.sections

    # Section count/order -- exactly six, in this order, no seventh.
    if tuple(sections.keys()) != _REQUIRED_SECTION_ORDER:
        violations.append(
            "SECTION_ORDER_MISMATCH: "
            f"expected {_REQUIRED_SECTION_ORDER}, got {tuple(sections.keys())}"
        )

    # Reference-label parity: every cited label resolves to a real staged
    # reference. A Picture/Video cited only inline inside a Subject
    # definition (never given its own standalone "<Picture N> is..."
    # line) is VALID per the official inline-source rule -- this checks
    # existence of the underlying reference, not presence of a standalone
    # definition line.
    staged_picture_slots = {
        ref.slot_index for ref in selected_references if ref.slot_kind is ReferenceSlotKind.PICTURE
    }
    staged_video_slots = {
        ref.slot_index for ref in selected_references if ref.slot_kind is ReferenceSlotKind.VIDEO
    }
    subject_indexes = {binding.subject_index for binding in spec.bindings}
    full_text = "\n\n".join(sections.values())
    for label_kind, index_str in _LABEL_REF_RE.findall(full_text):
        index = int(index_str)
        if label_kind == "Subject" and index not in subject_indexes:
            violations.append(f"UNDEFINED_LABEL: <Subject {index}> has no matching binding")
        elif label_kind == "Picture" and index not in staged_picture_slots:
            violations.append(f"UNDEFINED_LABEL: <Picture {index}> has no staged Picture reference")
        elif label_kind == "Video" and index not in staged_video_slots:
            violations.append(f"UNDEFINED_LABEL: <Video {index}> has no staged Video reference")
        # <Audio N> parity is already covered by unmapped_audio_references above.

    # (Sx) must never appear in retention_analysis (ref-en.txt SS5.4: "Do
    # not write (Sx) in retention_analysis").
    retention_text = sections.get("retention_analysis", "")
    if _SX_RE.search(retention_text):
        violations.append("SPEAKER_ID_IN_RETENTION_ANALYSIS")

    # Retention relationship markers must be legal official values. Only
    # check lines that actually declare a marker (": <word> -").
    for line in retention_text.splitlines():
        marker_match = re.search(r":\s*([a-z_]+)\s*-", line)
        if not marker_match:
            continue
        marker = marker_match.group(1)
        is_audio_line = line.strip().startswith("<Audio")
        legal = _AUDIO_RETENTION_MARKERS if is_audio_line else _VISIBLE_RETENTION_MARKERS
        if marker not in legal:
            violations.append(f"ILLEGAL_RETENTION_MARKER: {marker!r} in {line.strip()!r}")

    # Summary task-type prefix must be one of the six legal values
    # (possibly '+'-combined).
    summary_text = sections.get("summary", "")
    prefix_match = _SUMMARY_PREFIX_RE.match(summary_text.strip())
    if prefix_match:
        task_types = [item.strip() for item in prefix_match.group(1).split("+")]
        illegal = [item for item in task_types if item not in _SUMMARY_TASK_TYPES]
        if illegal:
            violations.append(f"ILLEGAL_SUMMARY_TASK_TYPE: {illegal}")
    else:
        violations.append("SUMMARY_MISSING_TASK_TYPE_PREFIX")

    return tuple(dict.fromkeys(violations))


def build_h3_prompt_contract_audit(
    spec: ClipSpec,
    execution_result: H3ExecutionPromptResult,
    *,
    speech_requirement: str = "OPTIONAL",
    selected_references: Sequence[ReferenceInjection] = (),
    speaker_audio_tags: Mapping[str, str] | None = None,
    final_comfy_prompt_sha256: str | None = None,
    intent: ResolvedExecutionIntent | None = None,
) -> H3PromptContractAudit:
    """Synthesize a full structured audit of the ACTUAL compiled prompt.

    ``intent`` may be supplied by the caller (``project_h3_execution_prompt``
    already resolved one) to avoid a second resolution; if omitted, this
    function re-resolves it deterministically from the same inputs used to
    build the prompt via ``execution_result`` (same helper, not a parallel
    reimplementation -- see ``resolve_execution_intent``).
    """

    text = execution_result.text
    ordered_turns = sorted(spec.dialogue_turns, key=lambda item: item.order)
    speaker_order = tuple(dict.fromkeys(turn.speaker_key for turn in ordered_turns))
    audio_tags = dict(speaker_audio_tags or {})

    if intent is None:
        intent = resolve_execution_intent(
            spec, speaker_audio_tags=audio_tags, workflow_role=None
        )

    contradiction_errors = validate_resolved_execution_intent(
        intent, spec, speech_requirement=speech_requirement
    )

    dialogue_occurrences: dict[str, int] = {}
    duplicate_dialogue_error = False
    if execution_result.mode != "SILENT":
        try:
            dialogue_occurrences = validate_dialogue_occurrences(text, spec)
        except Exception:
            duplicate_dialogue_error = True

    actual_dialogue_tag_count = text.count("<d>")
    actual_exact_dialogue_occurrence_count = sum(dialogue_occurrences.values())

    # Audio-reference role-mapping completeness. Production already filters
    # inactive-speaker audio out of `selected_references` before injection
    # (`select_speaker_aware_references`) -- this stays an invariant guard,
    # not a fix for a currently-live defect.
    speaker_by_slot = _speaker_key_by_audio_slot(spec)
    active_speaker_set = set(intent_active_speakers := execution_result.active_speakers)
    audio_refs = [ref for ref in selected_references if ref.slot_kind is ReferenceSlotKind.AUDIO]
    staged_audio_reference_count = len(audio_refs)
    mapped_audio_reference_count = 0
    unmapped_audio_references: list[str] = []
    inactive_voice_references: list[str] = []
    for ref in audio_refs:
        owner = ref.speaker_key or speaker_by_slot.get(ref.slot_index)
        if owner and owner in active_speaker_set and audio_tags.get(owner):
            mapped_audio_reference_count += 1
            continue
        if owner and owner not in active_speaker_set:
            inactive_voice_references.append(owner)
        unmapped_audio_references.append(f"slot={ref.slot_index} speaker={owner or 'UNKNOWN'}")

    # Speech-prose-outside-dialogue, restricted to sections where narrative
    # prose (not the exact dialogue tag itself) lives -- scanning the whole
    # compiled text is fine since <d>...</d> spans always resolve within
    # their own sentence per the check's own design.
    speech_leak = (
        _find_positive_speech_prose_outside_dialogue(text)
        if execution_result.mode != "SILENT"
        else ()
    )
    previous_ending_speech_leak = _find_positive_speech_prose_outside_dialogue(intent.continuity)
    soundscape_speech_leak = _find_positive_speech_prose_outside_dialogue(intent.audio_policy)

    strong_metadata, weak_metadata = _scan_internal_metadata(text)
    placeholder_leak = _scan_placeholder_prose(text)

    # Camera/transition AUTHORITY count, not sentence count: a single
    # resolved camera plan legitimately has START/MOVEMENT/END clauses in
    # one paragraph. Reuse the SAME contradiction detectors
    # validate_resolved_execution_intent already ran -- a genuine second,
    # conflicting authority is exactly what those checks exist to catch.
    camera_conflict = any(
        error.startswith("RESOLVED_INTENT_STATIC_AND_MOVING_CAMERA_SAME_SHOT")
        for error in contradiction_errors
    )
    transition_conflict = any(
        error.startswith("RESOLVED_INTENT_CONTINUOUS_AND_CUT_SAME_BOUNDARY")
        for error in contradiction_errors
    )
    camera_instruction_count = 2 if camera_conflict else (1 if intent.camera.strip() else 0)
    transition_instruction_count = 2 if transition_conflict else 1

    compiler_sha = execution_result.sha256
    if final_comfy_prompt_sha256 is None:
        prompt_parity = "PENDING"
    elif final_comfy_prompt_sha256 == compiler_sha:
        prompt_parity = "PASS"
    else:
        prompt_parity = "FAIL"

    subject_to_speaker: dict[int, str] = {
        binding.subject_index: binding.speaker_key for binding in spec.bindings
    }

    # Objective/structural checks: hard blocks. These are precise counting/
    # equality checks with near-zero false-positive surface.
    blocking: list[str] = list(contradiction_errors)
    if duplicate_dialogue_error:
        blocking.append("DIALOGUE_DUPLICATED_IN_EXECUTION_PROMPT")
    if unmapped_audio_references:
        blocking.append("UNMAPPED_AUDIO_REFERENCE")
    if prompt_parity == "FAIL":
        blocking.append("PROMPT_PARITY_MISMATCH")
    if speech_requirement == "REQUIRED" and actual_exact_dialogue_occurrence_count == 0:
        blocking.append("REQUIRED_SPEECH_ZERO_EXACT_DIALOGUE")
    if len(ordered_turns) and actual_exact_dialogue_occurrence_count > len(ordered_turns):
        blocking.append("DIALOGUE_OCCURRENCE_COUNT_EXCEEDS_EXPECTED")
    if strong_metadata:
        blocking.append("MODEL_FACING_INTERNAL_METADATA_LEAK")
    if _MACRO_OPEN_ENDED_SPEECH_RE.search(text):
        blocking.append("CURRENT_SEGMENT_OPEN_ENDED_SPEECH_LEAK")

    # LF2-R4T-F16: Hard speaker-conflict and contradiction gates
    silent_present_speakers = set(spec.present_subject_keys or (b.speaker_key for b in spec.bindings)) - active_speaker_set
    for spk in silent_present_speakers:
        binding = next((b for b in spec.bindings if b.speaker_key == spk), None)
        if binding:
            pattern = re.compile(rf"\b{re.escape(binding.character_label)}\s+(?:speaks|talks|is speaking|is talking|begins speaking)\b", re.I)
            if pattern.search(text):
                blocking.append("SILENT_LISTENER_SPEECH_SEMANTIC_LEAK")
                break

    if "continues walking and talking" in text.lower() or "keeps talking" in text.lower():
        blocking.append("ENDING_STATE_SPEECH_CONTRADICTION")

    if previous_ending_speech_leak:
        blocking.append("PREVIOUS_ENDING_SPEAKER_CARRYOVER_CONFLICT")

    # Audit timeline lines for speech leaks in silent events
    for t_line in execution_result.text.split("\n"):
        t_line_stripped = t_line.strip()
        if (
            t_line_stripped.startswith("0.00s-")
            and ("Establishing physical beat:" in t_line_stripped or "Physical action:" in t_line_stripped)
            and any(term in t_line_stripped.lower() for term in ("speaks with", "launches into", "speaks excitedly", "begins speaking"))
        ):
            blocking.append("TIMELINE_SILENT_EVENT_SPEECH_LEAK")
            break


    # Heuristic prose-leak scans: advisory only during burn-in (see the
    # `warnings` field docstring) -- proven capable of a real false
    # positive against production fixtures on first real use.
    prose_warnings: list[str] = []
    if speech_leak:
        prose_warnings.append("POSITIVE_SPEECH_PROSE_OUTSIDE_DIALOGUE")
    if previous_ending_speech_leak:
        prose_warnings.append("PREVIOUS_ENDING_SPEECH_LEAK")
    if soundscape_speech_leak:
        prose_warnings.append("SOUNDSCAPE_SPEECH_LEAK")
    if strong_metadata:
        prose_warnings.append("INTERNAL_METADATA_LEAK")
    if placeholder_leak:
        prose_warnings.append("PLACEHOLDER_PROSE_LEAK")

    official_format_violations = _check_official_conformance(
        execution_result, spec, selected_references=selected_references
    )

    return H3PromptContractAudit(
        speech_requirement=speech_requirement,
        dialogue_mode=str(getattr(spec, "dialogue_mode", "") or ""),
        expected_turn_count=len(ordered_turns),
        expected_dialogue_texts=tuple(turn.text for turn in ordered_turns),
        actual_dialogue_tag_count=actual_dialogue_tag_count,
        actual_exact_dialogue_occurrence_count=actual_exact_dialogue_occurrence_count,
        speaker_order=speaker_order,
        subject_to_speaker_mapping=subject_to_speaker,
        speaker_to_voice_reference_mapping=dict(audio_tags),
        staged_audio_reference_count=staged_audio_reference_count,
        mapped_audio_reference_count=mapped_audio_reference_count,
        unmapped_audio_references=tuple(unmapped_audio_references),
        active_speakers=tuple(intent_active_speakers),
        inactive_voice_references=tuple(dict.fromkeys(inactive_voice_references)),
        positive_speech_prose_outside_dialogue=speech_leak,
        previous_ending_speech_leak=previous_ending_speech_leak,
        soundscape_speech_leak=soundscape_speech_leak,
        camera_instruction_count=camera_instruction_count,
        transition_instruction_count=transition_instruction_count,
        internal_metadata_leak=strong_metadata,
        internal_metadata_warnings=weak_metadata,
        placeholder_prose_leak=placeholder_leak,
        warnings=tuple(dict.fromkeys(prose_warnings)),
        official_format_violations=official_format_violations,
        compiler_h3_prompt_sha256=compiler_sha,
        final_comfy_h3_prompt_sha256=final_comfy_prompt_sha256,
        prompt_parity=prompt_parity,
        blocking_violations=tuple(dict.fromkeys(blocking)),
    )


__all__ = ["H3PromptContractAudit", "build_h3_prompt_contract_audit"]
