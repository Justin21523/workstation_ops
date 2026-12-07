"""Backend-owned speech execution contract for one H3 candidate."""

from __future__ import annotations

import hashlib
import re
import uuid
from itertools import pairwise
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator

from h3_studio.domain.enums import SpeechDeliveryIntent, SpeechRate
from h3_studio.production.speech_delivery import delivery_intent_rate_wps, speech_rate_wps
from h3_studio.production.speech_timing_estimator import (
    DEFAULT_UNCERTAINTY_MARGIN,
    resolve_speech_timing_estimator,
)


class DialogueTurnSchedule(BaseModel):
    """A deterministic turn and optional handoff interval."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    order: int = Field(ge=1)
    speaker_key: str = Field(min_length=1)
    text: str = Field(min_length=1)
    line_id: str | None = None
    delivery: tuple[str, ...] = ()
    delivery_intent: SpeechDeliveryIntent | None = None
    speech_rate: SpeechRate | None = None
    handoff_silence_seconds: float = Field(default=0.0, ge=0.0, le=2.0)


class SpeechContract(BaseModel):
    """Explicit executable audio intent, separate from free-form ClipSpec.audio."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["SILENT", "DIALOGUE"]
    dialogue_turns: tuple[DialogueTurnSchedule, ...] = ()
    active_speakers: tuple[str, ...] = ()
    intentional_vocal_events: tuple[str, ...] = ()
    ambience_events: tuple[str, ...] = ()
    foley_events: tuple[str, ...] = ()

    @classmethod
    def from_clip_spec(cls, spec: Any) -> SpeechContract:
        ordered_turns = tuple(sorted(spec.dialogue_turns, key=lambda item: item.order))
        turns = tuple(
            DialogueTurnSchedule(
                order=turn.order,
                speaker_key=turn.speaker_key,
                text=turn.text,
                line_id=getattr(turn, "line_id", None),
                delivery=tuple(turn.delivery),
                delivery_intent=getattr(turn, "delivery_intent", None),
                speech_rate=getattr(turn, "speech_rate", None),
                handoff_silence_seconds=(
                    float(spec.silent_tail_seconds)
                    if index < len(ordered_turns) - 1
                    and turn.speaker_key != ordered_turns[index + 1].speaker_key
                    else 0.0
                ),
            )
            for index, turn in enumerate(ordered_turns)
        )
        mode = "DIALOGUE" if turns or spec.intentional_vocal_events else "SILENT"
        return cls(
            mode=mode,
            dialogue_turns=turns,
            active_speakers=tuple(dict.fromkeys(turn.speaker_key for turn in turns)),
            intentional_vocal_events=tuple(spec.intentional_vocal_events),
            ambience_events=(str(spec.audio).strip(),) if str(spec.audio).strip() else (),
            foley_events=(),
        )

    def validate_contract(self) -> list[str]:
        errors: list[str] = []
        if self.mode == "SILENT":
            if self.dialogue_turns or self.active_speakers or self.intentional_vocal_events:
                errors.append("SILENT_CONTRACT_MISMATCH")
        elif not self.dialogue_turns and not self.intentional_vocal_events:
            errors.append("DIALOGUE_CONTRACT_MISSING_TURNS")
        return errors


class DialogueTimingBudget(BaseModel):
    """Pre-render speech feasibility evidence.

    Timing profiles are generic and may be supplied by a character authority;
    the planner cannot enlarge the resulting safety budget.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    effective_new_footage_sec: float = Field(ge=0)
    silent_head_sec: float = Field(ge=0)
    silent_tail_sec: float = Field(ge=0)
    speaker_handoff_count: int = Field(ge=0)
    handoff_allowance_sec: float = Field(ge=0)
    non_speech_action_allowance_sec: float = Field(ge=0)
    listener_reaction_allowance_sec: float = Field(default=0.0, ge=0)
    camera_movement_allowance_sec: float = Field(default=0.0, ge=0)
    available_speech_sec: float = Field(ge=0)
    estimated_speech_sec: float = Field(ge=0)
    # Batch K: full duration-model breakdown.  ``estimated_speech_sec`` is
    # kept as an alias of ``expected_speech_sec`` for backward compatibility
    # with existing callers/telemetry; ``safe_speech_sec`` (expected plus the
    # uncertainty allowance) is the conservative value hard feasibility
    # (``status == "BLOCK"``) is based on.
    expected_speech_sec: float = Field(default=0.0, ge=0)
    safe_speech_sec: float = Field(default=0.0, ge=0)
    uncertainty_margin: float = Field(default=0.0, ge=0)
    speech_density: float = Field(ge=0)
    per_turn_estimates: tuple[dict[str, Any], ...] = ()
    margin_sec: float
    status: Literal["PASS", "WARNING", "BLOCK"]
    codes: tuple[str, ...] = ()
    language: str = "English"
    profile: dict[str, Any] = Field(default_factory=dict)
    split_required: bool = False
    suggested_segment_count: int = 1
    suggested_word_budget: int = 0
    split_policy: str = ""


class DialogueBoundaryHint(BaseModel):
    """Planner hint anchored to authored text, never to executable indices."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    hint_type: Literal["SEMANTIC", "TURN", "SENTENCE", "CLAUSE", "PHRASE", "BREATH", "DRAMATIC_BREAK"]
    after_text: str = Field(min_length=1, max_length=160)


class DialogueSegment(BaseModel):
    """An exact, ordered part of a line carried across continuation Clips.

    LF2-R4T-F14-Q3: ``text`` may be empty ONLY when ``is_silent`` is True (a
    full silent/reaction Arc beat, see production/dialogue_arc.py) --
    ``speaker_key`` still carries the last known real speaker for
    continuity bookkeeping (never treated as "speaking"). An empty ``text``
    with ``is_silent`` False is never valid: this is what stops a corrupt or
    accidentally-empty spoken segment from being silently read as an
    intentional pause.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    continuation_id: str = Field(min_length=1)
    source_turn_order: int = Field(ge=1)
    segment_index: int = Field(ge=1)
    segment_count: int = Field(ge=1)
    speaker_key: str = Field(min_length=1)
    text: str = Field(min_length=0, default="")
    is_final: bool
    estimated_speech_sec: float = Field(ge=0)
    speech_rate: SpeechRate | None = None
    is_silent: bool = False
    utterance_state: Literal["COMPLETE", "INTERRUPTED", "TRAILING_OFF"] = "COMPLETE"
    interrupts_turn_order: int | None = Field(default=None, ge=1)
    boundary_hint: DialogueBoundaryHint | None = None

    @model_validator(mode="after")
    def _text_matches_silence(self) -> DialogueSegment:
        if not self.is_silent and not self.text:
            raise ValueError(
                "DIALOGUE_SEGMENT_EMPTY_TEXT_NOT_SILENT: an empty segment must be "
                "explicitly is_silent=True -- empty text alone is never treated as "
                "an intentional pause"
            )
        return self

    @property
    def continues_from_previous_clip(self) -> bool:
        """Batch K: derived, never persisted -- see ``segment_index``/``segment_count``."""
        return self.segment_index > 1

    @property
    def continues_into_next_clip(self) -> bool:
        """Batch K: derived, never persisted -- see ``segment_index``/``segment_count``."""
        return self.segment_index < self.segment_count


class DialogueSplitPlan(BaseModel):
    """Durable planning evidence for a multi-Clip dialogue continuation.

    A split is a plan, not an implicit render retry.  Every segment must be
    materialized as its own Clip and approved before the next segment becomes
    the canonical continuation source.  This keeps the normal Clip/Candidate
    and approved-latent invariants intact.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    continuation_id: str = Field(min_length=1)
    source_dialogue_sha256: str = Field(min_length=64, max_length=64)
    effective_new_footage_sec: float = Field(ge=0)
    segment_count: int = Field(ge=2)
    segments: tuple[DialogueSegment, ...] = Field(min_length=2)
    continuity_policy: str = (
        "SEGMENT_ORDERED_APPROVED_CONTINUATION; each segment is a separate Clip; "
        "next segment loads only the previous approved canonical Clip"
    )

    @classmethod
    def from_segments(
        cls,
        *,
        source_text: str,
        effective_new_footage_sec: float,
        segments: tuple[DialogueSegment, ...],
    ) -> DialogueSplitPlan:
        digest = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
        if len(segments) < 2:
            raise ValueError("dialogue split requires at least two segments")
        return cls(
            continuation_id=segments[0].continuation_id,
            source_dialogue_sha256=digest,
            effective_new_footage_sec=effective_new_footage_sec,
            segment_count=len(segments),
            segments=segments,
        )


# LF2-R4T-F14-D2 (F14-A finding): sentence-final and clause-internal
# punctuation were previously searched together with equal priority, so a
# nearby comma could win over a farther-back but stronger sentence boundary
# within the same search window. A natural boundary hierarchy reads better
# and never changes where a split lands when only one tier is present in the
# window (the old single-tier behavior is a strict subset of tier 3 here).
_SENTENCE_BOUNDARY = re.compile(r"[.!?]$")
_STRONG_CLAUSE_BOUNDARY = re.compile(r"[;:—]$")
_WEAK_CLAUSE_BOUNDARY = re.compile(r"[,]$")
_BOUNDARY_TIERS = (_SENTENCE_BOUNDARY, _STRONG_CLAUSE_BOUNDARY, _WEAK_CLAUSE_BOUNDARY)


def _validated_hint_cut(tokens: list[str], hint: DialogueBoundaryHint) -> int | None:
    """Resolve a planner hint to a word boundary in authored text.

    The hint is deliberately text anchored.  It cannot address a latent or
    Clip index, and a repeated/absent anchor is rejected rather than guessed.
    """
    authored = " ".join(tokens).strip()
    anchor = " ".join(hint.after_text.split()).strip()
    if not anchor:
        raise ValueError("DIALOGUE_BOUNDARY_HINT_UNRESOLVED")
    occurrences = authored.casefold().count(anchor.casefold())
    if occurrences != 1:
        raise ValueError(
            "DIALOGUE_BOUNDARY_HINT_UNRESOLVED"
            if occurrences == 0
            else "DIALOGUE_BOUNDARY_HINT_AMBIGUOUS"
        )
    anchor_words = anchor.split()
    authored_words = authored.split()
    cut = len(anchor_words)
    if [word.casefold() for word in authored_words[:cut]] != [
        word.casefold() for word in anchor_words
    ]:
        raise ValueError("DIALOGUE_BOUNDARY_HINT_MUST_END_AT_AUTHORED_PREFIX")
    if cut >= len(authored_words):
        return None
    return cut


def _split_tokens_at_boundary(
    tokens: list[str],
    max_words: int,
    *,
    boundary_hint: DialogueBoundaryHint | None = None,
) -> list[str]:
    """Split without rewriting text, preferring the strongest available
    natural boundary in the search window: complete sentence (. ! ?) over
    strong clause (; : —) over weak clause (,) over a plain word-count
    fallback. Never splits mid-word."""
    chunks: list[str] = []
    cursor = 0
    hint_cut = (
        _validated_hint_cut(tokens, boundary_hint)
        if boundary_hint is not None
        else None
    )
    while cursor < len(tokens):
        end = min(cursor + max_words, len(tokens))
        if hint_cut is not None and cursor < hint_cut <= end:
            end = hint_cut
            hint_cut = None
        if end < len(tokens):
            search_floor = cursor + max(1, max_words // 2) - 1
            for tier in _BOUNDARY_TIERS:
                found = None
                for candidate in range(end, search_floor, -1):
                    if tier.search(tokens[candidate - 1]):
                        found = candidate
                        break
                if found is not None:
                    end = found
                    break
        chunks.append(" ".join(tokens[cursor:end]))
        cursor = end
    return chunks


def _max_words_for_segment_index(
    segment_index: int, *, segment_word_budgets: tuple[int, ...]
) -> int:
    """Segment 0 (the first produced chunk) gets ``segment_word_budgets[0]``;
    every subsequent chunk reuses the LAST entry -- for the real START-vs-
    CONTINUE case that last entry is the smaller CONTINUE budget, so any
    chunk beyond the initially-known roles conservatively assumes the
    smaller of the two rather than silently reverting to the larger START
    number a later chunk was never entitled to.
    """
    if segment_index < len(segment_word_budgets):
        return segment_word_budgets[segment_index]
    return segment_word_budgets[-1]


def _footage_to_max_words(
    effective_footage_sec: float,
    *,
    spec: Any,
    profile: dict[str, float],
) -> int:
    max_seconds = max(
        0.0,
        float(effective_footage_sec)
        - float(getattr(spec, "silent_head_seconds", 0.0))
        - float(getattr(spec, "silent_tail_seconds", 0.0))
        - 0.65,
    )
    return max(1, int(max_seconds * profile.get("normal_wps", 2.65)))


def split_dialogue_turns(
    spec: Any,
    *,
    effective_new_footage_sec: float,
    language: str = "English",
    timing_profiles: dict[str, dict[str, float]] | None = None,
    continuation_id: str | None = None,
) -> tuple[DialogueSegment, ...]:
    """Create an exact multi-Clip continuation plan for over-budget speech.

    This function is deliberately not called implicitly by H3 submission. The
    caller must persist/approve the returned segments as future Clip work so
    each segment gets its own actual ending and continuity evidence.
    """
    profiles = timing_profiles or DEFAULT_TIMING_PROFILES
    profile = profiles.get(language, profiles.get("English", DEFAULT_TIMING_PROFILES["English"]))
    max_seconds = max(
        0.0,
        float(effective_new_footage_sec)
        - float(getattr(spec, "silent_head_seconds", 0.0))
        - float(getattr(spec, "silent_tail_seconds", 0.0))
        - 0.65,
    )
    max_words = max(1, int(max_seconds * profile.get("normal_wps", 2.65)))
    raw: list[
        tuple[
            int,
            str,
            str,
            Literal["COMPLETE", "INTERRUPTED", "TRAILING_OFF"],
            int | None,
            DialogueBoundaryHint | None,
            SpeechRate | None,
        ]
    ] = []
    for turn in sorted(spec.dialogue_turns, key=lambda item: item.order):
        tokens = str(turn.text).split()
        pieces = _split_tokens_at_boundary(
            tokens,
            max_words,
            boundary_hint=getattr(turn, "boundary_hint", None),
        )
        for piece_index, text in enumerate(pieces):
            # Completion/interruption is a property of the authored
            # utterance, not of an arbitrary physical split fragment.
            state = cast(
                Literal["COMPLETE", "INTERRUPTED", "TRAILING_OFF"],
                getattr(turn, "utterance_state", "COMPLETE"),
            )
            raw.append(
                (
                    turn.order,
                    turn.speaker_key,
                    text,
                    state,
                    getattr(turn, "interrupts_turn_order", None)
                    if piece_index == len(pieces) - 1
                    else None,
                    getattr(turn, "boundary_hint", None)
                    if piece_index == len(pieces) - 1
                    else None,
                    getattr(turn, "speech_rate", None),
                )
            )
    chain_id = continuation_id or str(uuid.uuid4())
    count = len(raw)
    return tuple(
        DialogueSegment(
            continuation_id=chain_id,
            source_turn_order=order,
            segment_index=index,
            segment_count=count,
            speaker_key=speaker,
            text=text,
            is_final=index == count,
            estimated_speech_sec=round(
                len(re.findall(r"\b[\w'-]+\b", text)) / max(profile.get("normal_wps", 2.65), 0.1),
                6,
            ),
            utterance_state=utterance_state,
            interrupts_turn_order=interrupts_turn_order,
            boundary_hint=boundary_hint,
            speech_rate=speech_rate,
        )
        for index, (
            order,
            speaker,
            text,
            utterance_state,
            interrupts_turn_order,
            boundary_hint,
            speech_rate,
        ) in enumerate(raw, 1)
    )


def build_dialogue_split_plan(
    spec: Any,
    *,
    effective_new_footage_sec: float,
    language: str = "English",
    timing_profiles: dict[str, dict[str, float]] | None = None,
    continuation_id: str | None = None,
) -> DialogueSplitPlan:
    """Build the explicit continuation plan shown for over-budget dialogue."""

    segments = split_dialogue_turns(
        spec,
        effective_new_footage_sec=effective_new_footage_sec,
        language=language,
        timing_profiles=timing_profiles,
        continuation_id=continuation_id,
    )
    source_text = "\n".join(
        str(turn.text) for turn in sorted(spec.dialogue_turns, key=lambda item: item.order)
    )
    return DialogueSplitPlan.from_segments(
        source_text=source_text,
        effective_new_footage_sec=effective_new_footage_sec,
        segments=segments,
    )


def split_dialogue_turns_role_aware(
    spec: Any,
    *,
    segment_effective_footage_sec: tuple[float, ...],
    language: str = "English",
    timing_profiles: dict[str, dict[str, float]] | None = None,
    continuation_id: str | None = None,
) -> tuple[DialogueSegment, ...]:
    """Role-aware sibling of ``split_dialogue_turns``.

    LF2-R4T-F15-G-P2 (Finding 2): ``split_dialogue_turns`` sizes every
    produced segment against ONE global ``effective_new_footage_sec`` --
    correct only when every segment renders under the SAME workflow role.
    A long single utterance's segment 1 renders START, but segment 2+
    render CONTINUE, under a materially smaller budget
    (``story/packet.py``'s ``start_effective_duration_sec`` vs
    ``continuation_effective_duration_sec``). Sizing segment 2+ against the
    START number (the historical bug) can produce a segment that does not
    actually fit its own real CONTINUE-role render budget.

    ``segment_effective_footage_sec`` is the caller-supplied budget vector,
    ordered by segment ordinal (index 0 = the first produced segment); the
    LAST entry is reused for any additional segment beyond the given
    length (the conservative choice, since the caller's vector always ends
    on the smaller CONTINUE budget once more than one role is known). This
    function does not compute those numbers itself -- the runtime/pacing
    authority (``story/packet.py``'s START/CONTINUE geometry resolution)
    remains the sole source of the actual duration numbers; this is purely
    a consumer.
    """
    if not segment_effective_footage_sec:
        raise ValueError("segment_effective_footage_sec must be non-empty")
    profiles = timing_profiles or DEFAULT_TIMING_PROFILES
    profile = dict(profiles.get(language, profiles.get("English", DEFAULT_TIMING_PROFILES["English"])))
    word_budgets = tuple(
        _footage_to_max_words(footage, spec=spec, profile=profile)
        for footage in segment_effective_footage_sec
    )
    raw: list[
        tuple[
            int,
            str,
            str,
            Literal["COMPLETE", "INTERRUPTED", "TRAILING_OFF"],
            int | None,
            DialogueBoundaryHint | None,
            SpeechRate | None,
        ]
    ] = []
    for turn in sorted(spec.dialogue_turns, key=lambda item: item.order):
        tokens = str(turn.text).split()
        pieces: list[str] = []
        cursor = 0
        segment_ordinal = 0
        boundary_hint = getattr(turn, "boundary_hint", None)
        while cursor < len(tokens):
            max_words = _max_words_for_segment_index(
                segment_ordinal, segment_word_budgets=word_budgets
            )
            piece_tokens = _split_tokens_at_boundary(
                tokens[cursor:],
                max_words,
                boundary_hint=boundary_hint if cursor == 0 else None,
            )
            first_piece = piece_tokens[0]
            pieces.append(first_piece)
            cursor += len(first_piece.split())
            segment_ordinal += 1
        for piece_index, text in enumerate(pieces):
            state = cast(
                Literal["COMPLETE", "INTERRUPTED", "TRAILING_OFF"],
                getattr(turn, "utterance_state", "COMPLETE"),
            )
            raw.append(
                (
                    turn.order,
                    turn.speaker_key,
                    text,
                    state,
                    getattr(turn, "interrupts_turn_order", None)
                    if piece_index == len(pieces) - 1
                    else None,
                    getattr(turn, "boundary_hint", None)
                    if piece_index == len(pieces) - 1
                    else None,
                    getattr(turn, "speech_rate", None),
                )
            )
    chain_id = continuation_id or str(uuid.uuid4())
    count = len(raw)
    return tuple(
        DialogueSegment(
            continuation_id=chain_id,
            source_turn_order=order,
            segment_index=index,
            segment_count=count,
            speaker_key=speaker,
            text=text,
            is_final=index == count,
            estimated_speech_sec=round(
                len(re.findall(r"\b[\w'-]+\b", text)) / max(profile.get("normal_wps", 2.65), 0.1),
                6,
            ),
            utterance_state=utterance_state,
            interrupts_turn_order=interrupts_turn_order,
            boundary_hint=boundary_hint,
            speech_rate=speech_rate,
        )
        for index, (
            order,
            speaker,
            text,
            utterance_state,
            interrupts_turn_order,
            boundary_hint,
            speech_rate,
        ) in enumerate(raw, 1)
    )


def build_dialogue_split_plan_role_aware(
    spec: Any,
    *,
    segment_effective_footage_sec: tuple[float, ...],
    language: str = "English",
    timing_profiles: dict[str, dict[str, float]] | None = None,
    continuation_id: str | None = None,
) -> DialogueSplitPlan:
    """Role-aware sibling of ``build_dialogue_split_plan`` -- see
    ``split_dialogue_turns_role_aware`` for the fix this closes."""

    segments = split_dialogue_turns_role_aware(
        spec,
        segment_effective_footage_sec=segment_effective_footage_sec,
        language=language,
        timing_profiles=timing_profiles,
        continuation_id=continuation_id,
    )
    source_text = "\n".join(
        str(turn.text) for turn in sorted(spec.dialogue_turns, key=lambda item: item.order)
    )
    return DialogueSplitPlan.from_segments(
        source_text=source_text,
        effective_new_footage_sec=segment_effective_footage_sec[0],
        segments=segments,
    )


def segment_as_dialogue_turn(segment: DialogueSegment, *, line_id: str | None = None) -> dict[str, Any]:
    """Return the exact turn payload for one persisted continuation Clip.

    The caller must create a new Clip/plan for every returned segment.  The
    continuation ID and ordinal are intentionally retained as metadata so a
    later Clip cannot silently restart, reorder, or merge the requested line.
    """
    return {
        "order": 1,
        "speaker_key": segment.speaker_key,
        "text": segment.text,
        "line_id": line_id,
        "delivery": (),
        "speech_rate": segment.speech_rate,
        "continuation_id": segment.continuation_id,
        "segment_index": segment.segment_index,
        "segment_count": segment.segment_count,
        "is_final": segment.is_final,
        "utterance_state": segment.utterance_state,
        "interrupts_turn_order": segment.interrupts_turn_order,
        "boundary_hint": (
            segment.boundary_hint.model_dump(mode="json")
            if segment.boundary_hint is not None
            else None
        ),
    }


DEFAULT_TIMING_PROFILES: dict[str, dict[str, float]] = {
    "English": {"normal_wps": 2.65, "fast_wps": 3.05, "slow_wps": 2.15},
}
DEFAULT_HANDOFF_ALLOWANCE_SEC: float = 0.35
DEFAULT_NON_SPEECH_ACTION_ALLOWANCE_SEC: float = 0.65
DEFAULT_LISTENER_REACTION_ALLOWANCE_SEC: float = 0.25
DEFAULT_CAMERA_MOVEMENT_ALLOWANCE_SEC: float = 0.20


def compute_available_speech_seconds(
    effective_new_footage_sec: float,
    *,
    silent_head_sec: float = 0.0,
    silent_tail_sec: float = 0.0,
    handoff_count: int = 0,
    has_turns: bool = True,
    has_camera_movement: bool = False,
    handoff_allowance_sec: float = DEFAULT_HANDOFF_ALLOWANCE_SEC,
    listener_reaction_allowance_sec: float = DEFAULT_LISTENER_REACTION_ALLOWANCE_SEC,
    non_speech_action_allowance_sec: float = DEFAULT_NON_SPEECH_ACTION_ALLOWANCE_SEC,
    camera_movement_allowance_sec: float = DEFAULT_CAMERA_MOVEMENT_ALLOWANCE_SEC,
) -> float:
    """Compute available speech seconds using the authoritative timing formula.

    This single calculation is authoritative across pre-planning envelope
    generation and pre-H3 quality validation:
    PREPLAN_DIALOGUE_BUDGET_SOURCE == VALIDATION_DIALOGUE_BUDGET_SOURCE.
    """
    camera_allowance = camera_movement_allowance_sec if has_camera_movement and has_turns else 0.0
    reaction_allowance = listener_reaction_allowance_sec * handoff_count
    return max(
        0.0,
        float(effective_new_footage_sec)
        - float(silent_head_sec)
        - float(silent_tail_sec)
        - handoff_count * float(handoff_allowance_sec)
        - reaction_allowance
        - camera_allowance
        - (float(non_speech_action_allowance_sec) if has_turns else 0.0),
    )


# P12.14: script-aware word counting for the production timing gate.  The legacy ``\b[\w'-]+\b`` regex treats a whole
# run of CJK characters as ONE word, so a 48-character Chinese sentence "fit" any Clip (false PASS).  The gate now
# classifies every turn by script and never lets an unestimatable text pass silently.
_CJK_SUPPORTED_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
# Thai / Lao / Myanmar / Khmer: written without spaces, no pace model exists => cannot be estimated reliably.
_UNSPACED_UNSUPPORTED_RE = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff]")
_LATIN_WORD_RE = re.compile(r"\b[\w'-]+\b")


def classify_turn_script(text: str) -> Literal["SPACED", "CJK", "UNSUPPORTED_UNSPACED"]:
    if _UNSPACED_UNSUPPORTED_RE.search(text):
        return "UNSUPPORTED_UNSPACED"
    if _CJK_SUPPORTED_RE.search(text):
        return "CJK"
    return "SPACED"


def _cjk_turn_units(text: str) -> tuple[str, int, int]:
    """(detected language, CJK/kana/hangul pace units, embedded spaced-language words) for a CJK or mixed turn."""
    from h3_studio.production.adaptive_speech_timing import count_units, detect_language

    lang = detect_language(text, "Chinese")
    stripped = _CJK_SUPPORTED_RE.sub(" ", text)
    latin_words = len(_LATIN_WORD_RE.findall(stripped))
    cjk_units = count_units(_only_cjk(text), lang)
    return lang, cjk_units, latin_words


def _only_cjk(text: str) -> str:
    return "".join(ch for ch in text if _CJK_SUPPORTED_RE.match(ch))


def build_dialogue_timing_budget(
    spec: Any,
    *,
    effective_new_footage_sec: float,
    language: str = "English",
    timing_profiles: dict[str, dict[str, float]] | None = None,
    handoff_allowance_sec: float = DEFAULT_HANDOFF_ALLOWANCE_SEC,
    non_speech_action_allowance_sec: float = DEFAULT_NON_SPEECH_ACTION_ALLOWANCE_SEC,
    listener_reaction_allowance_sec: float = DEFAULT_LISTENER_REACTION_ALLOWANCE_SEC,
    camera_movement_allowance_sec: float = DEFAULT_CAMERA_MOVEMENT_ALLOWANCE_SEC,
    uncertainty_margin: float = DEFAULT_UNCERTAINTY_MARGIN,
    calibration_provider: Any = None,
    adaptive_duration_model: Any = None,
) -> DialogueTimingBudget:
    """Estimate available speech conservatively before H3 is called.

    P12.14: every turn is classified by SCRIPT.  Spaced scripts keep the exact legacy words/rate arithmetic.
    CJK / kana / hangul (and mixed text) are counted in their own pace units (CJK units at the language's
    bootstrap pace, embedded Latin words at the turn's wps), so a long Chinese sentence can no longer count as
    one word.  Thai/Lao/Myanmar/Khmer have no pace model: the turn is UNESTIMATABLE and the budget is BLOCK
    (fail closed) rather than being measured with an English default.  ``adaptive_duration_model`` (optional)
    supplies the pace/voice authority for the informational expected/safe values of CJK turns.
    """
    turns = tuple(sorted(spec.dialogue_turns, key=lambda item: item.order))
    profiles = timing_profiles or DEFAULT_TIMING_PROFILES
    profile = dict(profiles.get(language, profiles.get("English", DEFAULT_TIMING_PROFILES["English"])))
    head = float(getattr(spec, "silent_head_seconds", 0.0))
    tail = float(getattr(spec, "silent_tail_seconds", 0.0))
    handoffs = sum(
        1 for left, right in pairwise(turns) if left.speaker_key != right.speaker_key
    )
    shot_intent = getattr(spec, "shot_intent", None)
    movement = str(getattr(shot_intent, "camera_movement", "STATIC")).upper()
    camera_allowance = camera_movement_allowance_sec if movement != "STATIC" and turns else 0.0
    reaction_allowance = listener_reaction_allowance_sec * handoffs
    available = compute_available_speech_seconds(
        effective_new_footage_sec=float(effective_new_footage_sec),
        silent_head_sec=head,
        silent_tail_sec=tail,
        handoff_count=handoffs,
        has_turns=bool(turns),
        has_camera_movement=(movement != "STATIC"),
        handoff_allowance_sec=handoff_allowance_sec,
        listener_reaction_allowance_sec=listener_reaction_allowance_sec,
        non_speech_action_allowance_sec=non_speech_action_allowance_sec,
        camera_movement_allowance_sec=camera_movement_allowance_sec,
    )
    estimator = resolve_speech_timing_estimator(language)
    estimates: list[dict[str, Any]] = []
    unestimatable_orders: list[int] = []
    total = 0.0
    expected_total = 0.0
    safe_total = 0.0
    for index, turn in enumerate(turns):
        turn_text = str(turn.text)
        script_kind = classify_turn_script(turn_text)
        words = len(re.findall(r"\b[\w'-]+\b", turn_text))
        speech_rate = getattr(turn, "speech_rate", None)
        delivery_intent = getattr(turn, "delivery_intent", None)
        if speech_rate is not None:
            rate = speech_rate_wps(speech_rate, profile)
        elif delivery_intent is not None:
            # Typed delivery intent is the exclusive rate authority for this
            # turn -- legacy free-text delivery tags are never also
            # consulted for pace once the typed field is set.
            rate = delivery_intent_rate_wps(delivery_intent, profile)
        else:
            delivery = {str(item).casefold() for item in turn.delivery}
            rate = profile.get("normal_wps", 2.65)
            if "fast" in delivery or "quick" in delivery:
                rate = profile.get("fast_wps", rate)
            elif "slow" in delivery or "quiet" in delivery:
                rate = profile.get("slow_wps", rate)
        is_speaker_change = index > 0 and turns[index - 1].speaker_key != turn.speaker_key
        script_extra: dict[str, Any] = {"script_kind": script_kind}
        if script_kind == "UNSUPPORTED_UNSPACED":
            unestimatable_orders.append(int(turn.order))
            seconds = 0.0
            script_extra["unestimatable"] = True
            expected_turn = safe_turn = 0.0
        elif script_kind == "CJK":
            from h3_studio.production.adaptive_speech_timing import (
                AdaptiveSpeechDurationModel,
                delivery_from_speech_rate,
                language_pace,
            )

            cjk_lang, cjk_units, latin_words = _cjk_turn_units(turn_text)
            pace = language_pace(cjk_lang)
            pace_factor = rate / max(float(profile.get("normal_wps", 2.65)), 0.1)
            cjk_rate = max(pace.normal_units_per_sec * pace_factor, 0.1)
            seconds = cjk_units / cjk_rate + latin_words / max(rate, 0.1)
            words = cjk_units + latin_words
            model = adaptive_duration_model or AdaptiveSpeechDurationModel(legacy_gate_consistent=False)
            adaptive = model.estimate_text(
                turn_text, turn.speaker_key, delivery=delivery_from_speech_rate(speech_rate), language=cjk_lang
            )
            # Hard arithmetic stays like-for-like with the English path (lexical only; pauses/handoffs are already
            # deducted from ``available``).  The adaptive model only informs expected/safe values.
            expected_turn, safe_turn = max(seconds, adaptive.expected_duration_sec), max(seconds, adaptive.safe_duration_sec)
            script_extra.update({"language": cjk_lang, "cjk_units": cjk_units, "latin_words": latin_words, "cjk_units_per_sec": round(cjk_rate, 3)})
        else:
            seconds = words / max(rate, 0.1)
            expected_turn = safe_turn = None  # legacy estimator below
        total += seconds
        # Batch K: the full duration-model breakdown (punctuation pauses,
        # explicit pauses, handoff cost, uncertainty) is computed alongside
        # the legacy lexical-only total, purely additively -- it does not
        # change ``estimated_speech_sec``/``margin_sec``/``status``/``codes``
        # below, which remain the exact pre-Batch-K formula for backward
        # compatibility.  ``expected_speech_sec``/``safe_speech_sec`` are the
        # new conservative values later callers (e.g. temporal packing) use
        # for hard feasibility.
        if expected_turn is None:
            turn_estimate = estimator.estimate(
                turn,
                profile=profile,
                is_speaker_change=is_speaker_change,
                uncertainty_margin=uncertainty_margin,
            )
            expected_turn, safe_turn = turn_estimate.expected_duration_sec, turn_estimate.safe_duration_sec
        expected_total += expected_turn
        safe_total += safe_turn
        estimates.append({
            "order": turn.order,
            "speaker_key": turn.speaker_key,
            "word_count": words,
            "speech_rate_wps": rate,
            "estimated_sec": round(seconds, 6),
            "expected_duration_sec": round(expected_turn, 6),
            "safe_duration_sec": round(safe_turn, 6),
            **script_extra,
        })
    margin = available - total
    density = total / available if available > 0 else (float("inf") if total else 0.0)
    split_required = margin < 0 and bool(turns)
    suggested_word_budget = max(1, int(available * profile.get("normal_wps", 2.65)))
    suggested_segment_count = max(
        1,
        sum(
            len(_split_tokens_at_boundary(str(turn.text).split(), suggested_word_budget))
            for turn in turns
        ),
    )
    code_list: list[str] = []
    if margin < 0:
        code_list.append("DIALOGUE_DURATION_OVER_BUDGET")
        code_list.append("LIKELY_DIALOGUE_TRUNCATION")
    elif density >= 0.85:
        code_list.append("DIALOGUE_DENSITY_HIGH")
    if handoffs and reaction_allowance <= 0:
        code_list.append("INSUFFICIENT_REACTION_SPACE")
    if handoffs and float(effective_new_footage_sec) < handoffs * handoff_allowance_sec:
        code_list.append("INSUFFICIENT_HANDOFF_TIME")
    if unestimatable_orders:
        code_list.append("SPEECH_DURATION_UNESTIMATABLE_UNSPACED_SCRIPT")
    codes = tuple(code_list)
    status: Literal["PASS", "WARNING", "BLOCK"] = (
        "BLOCK" if margin < 0 or unestimatable_orders else "WARNING" if codes else "PASS"
    )
    return DialogueTimingBudget(
        effective_new_footage_sec=float(effective_new_footage_sec),
        silent_head_sec=head,
        silent_tail_sec=tail,
        speaker_handoff_count=handoffs,
        handoff_allowance_sec=handoff_allowance_sec,
        non_speech_action_allowance_sec=non_speech_action_allowance_sec,
        listener_reaction_allowance_sec=reaction_allowance,
        camera_movement_allowance_sec=camera_allowance,
        available_speech_sec=round(available, 6),
        estimated_speech_sec=round(total, 6),
        expected_speech_sec=round(expected_total, 6),
        safe_speech_sec=round(safe_total, 6),
        uncertainty_margin=uncertainty_margin,
        speech_density=round(density, 6) if density != float("inf") else density,
        per_turn_estimates=tuple(estimates),
        margin_sec=round(margin, 6),
        status=status,
        codes=codes,
        language=language,
        profile=profile,
        split_required=split_required,
        suggested_segment_count=suggested_segment_count,
        suggested_word_budget=suggested_word_budget,
        split_policy=(
            "PRESERVE_EXACT_TEXT_SPLIT_AT_WORD_OR_PUNCTUATION_BOUNDARIES; "
            "persist each segment as a future continuation Clip"
            if split_required
            else ""
        ),
    )


# ---------------------------------------------------------------------------
# SpeechBeat: pre-freeze long-dialogue closure authority
# (LF2 "H3 Production Studio" Q4 LONG_DIALOGUE_MULTI_CLIP repair)
#
# A real Q4 qualification failure traced to two confirmed input-side
# defects: (1) the existing word-count-driven splitter
# (``_split_tokens_at_boundary``, used by ``split_dialogue_turns_role_aware``
# above) can freeze a model-facing segment on a bare weak-clause comma
# boundary -- "First we walked along the harbor wall," is not a locally
# complete spoken unit, and H3 reliably continued it with hallucinated
# extra speech; (2) open-ended vocal-continuation prose ("Luca continues
# explaining...") leaked into the model-facing prompt outside the exact
# <d> dialogue event.
#
# SpeechBeat is a NEW, separate authority from DialogueSegment above: a
# DialogueSegment is a renderer-facing per-Clip text materialized under
# render-role timing budgets (comma/raw-cut fallback allowed, unchanged,
# used by existing production flows). A SpeechBeat is the semantic
# planning unit for LONG-DIALOGUE freezing specifically: one locally
# complete (sentence-closed) spoken unit. ``_split_tokens_at_boundary`` is
# deliberately left completely unmodified here -- no existing caller's
# behavior changes; this is an explicit, separately-invoked, stronger
# policy a caller must opt into for dialogue that is about to become
# frozen long-dialogue authority.
#
# Conservative and deterministic by design: no NLP dependency, no LLM
# call inside Candidate generation. Only a true sentence-final boundary
# (. ! ?) is ever accepted as a beat's terminal closure. A restricted,
# well-defined punctuation-only normalization (Path A -- comma before a
# coordinating conjunction) may convert a compound run-on sentence into
# separate complete sentences; the exact lexical word sequence is
# verified unchanged. Anything this cannot safely resolve raises
# ``LongDialogueReplanRequired`` (Path B: a genuinely new creative draft
# is needed upstream, before dialogue authority freezes) rather than
# silently emitting an unsafe fragment.
# ---------------------------------------------------------------------------


class SpeechBeat(BaseModel):
    """One locally-complete, immutable spoken unit of frozen long-dialogue
    authority. Distinct from ``DialogueSegment`` (renderer-facing per-Clip
    text) -- see module-level note above."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    beat_index: int = Field(ge=1)
    beat_count: int = Field(ge=1)
    speaker_key: str = Field(min_length=1)
    source_text: str = Field(min_length=1)
    model_facing_text: str = Field(min_length=1)
    closure: Literal["SENTENCE_COMPLETE"]
    normalization_kind: Literal["NONE", "PUNCTUATION_ONLY"] = "NONE"
    estimated_speech_sec: float = Field(ge=0)


class TargetPackingPlan(BaseModel):
    """Maps SpeechBeats to H3 render targets under a stated packing
    policy. ``ONE_COMPLETE_SPEECH_BEAT_PER_TARGET`` is the Q4
    qualification baseline (deliberate -- minimizes variables while long
    same-speaker multi-Clip dialogue is first qualified), never a
    permanent global architecture constraint: ``SpeechBeat`` and
    ``TargetPackingPlan`` are kept as separate abstractions specifically
    so multi-beat-per-target packing can be optimized later, against real
    timing budgets, without changing SpeechBeat authority itself."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    policy: Literal["ONE_COMPLETE_SPEECH_BEAT_PER_TARGET"]
    target_beat_indexes: tuple[tuple[int, ...], ...]

    @classmethod
    def one_beat_per_target(cls, beats: tuple[SpeechBeat, ...]) -> TargetPackingPlan:
        return cls(
            policy="ONE_COMPLETE_SPEECH_BEAT_PER_TARGET",
            target_beat_indexes=tuple((beat.beat_index,) for beat in beats),
        )


class LongDialogueReplanRequired(Exception):
    """Raised when a long-dialogue utterance cannot be materialized into
    locally-complete SpeechBeats -- within real per-beat timing budgets --
    using only deterministic punctuation-only normalization (Path A).

    A genuine creative replan (Path B: a new draft, potentially different
    wording) is required upstream, before any dialogue authority
    freezes. This must never be caught to silently fall back to an
    unsafe fragment."""

    def __init__(self, reason: str, *, unsafe_text: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.unsafe_text = unsafe_text


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_COORDINATING_CONJUNCTION_COMMA_RE = re.compile(
    r",\s+(and|but|then|so|or|yet|for|nor)\s+(?=[a-zA-Z])"
)


def _normalize_comma_conjunction_joins(text: str) -> tuple[str, bool]:
    """Path A deterministic normalization: a comma immediately followed by
    a coordinating conjunction is a well-defined compound-sentence join
    point -- convert it into a sentence boundary. Preserves the exact
    lexical word sequence: only punctuation and the following word's
    capitalization change, never vocabulary. Returns
    ``(normalized_text, was_changed)``."""

    def _replace(match: re.Match[str]) -> str:
        conjunction = match.group(1)
        return f". {conjunction[0].upper()}{conjunction[1:]} "

    normalized = _COORDINATING_CONJUNCTION_COMMA_RE.sub(_replace, text)
    return normalized, normalized != text


def plan_speech_beats(
    spec: Any,
    *,
    segment_effective_footage_sec: tuple[float, ...],
    language: str = "English",
    timing_profiles: dict[str, dict[str, float]] | None = None,
) -> tuple[SpeechBeat, ...]:
    """Materialize a long-dialogue turn's exact text into ordered,
    immutable, locally-complete ``SpeechBeat``s -- the primary Q4
    long-dialogue safety mechanism (see module note above). Raises
    ``LongDialogueReplanRequired`` rather than ever returning an unsafe
    (non-sentence-closed, or over-budget) beat.
    """
    turns = tuple(sorted(spec.dialogue_turns, key=lambda item: item.order))
    if len(turns) != 1:
        raise ValueError("plan_speech_beats currently supports exactly one long-dialogue turn")
    turn = turns[0]
    source_text = str(turn.text).strip()
    if not source_text:
        raise ValueError("plan_speech_beats requires non-empty dialogue text")

    normalized_text, was_normalized = _normalize_comma_conjunction_joins(source_text)

    source_words = re.findall(r"[\w'-]+", source_text.casefold())
    normalized_words = re.findall(r"[\w'-]+", normalized_text.casefold())
    if source_words != normalized_words:
        raise LongDialogueReplanRequired(
            "LEXICAL_SEQUENCE_CHANGED_BY_NORMALIZATION", unsafe_text=source_text
        )

    sentences = [piece.strip() for piece in _SENTENCE_SPLIT_RE.split(normalized_text) if piece.strip()]
    if not sentences:
        raise LongDialogueReplanRequired("NO_SENTENCE_BOUNDARY_FOUND", unsafe_text=source_text)
    for sentence in sentences:
        if not _SENTENCE_BOUNDARY.search(sentence):
            raise LongDialogueReplanRequired(
                "SEGMENT_ENDS_WITHOUT_SENTENCE_CLOSURE", unsafe_text=sentence
            )

    profiles = timing_profiles or DEFAULT_TIMING_PROFILES
    profile = dict(profiles.get(language, profiles.get("English", DEFAULT_TIMING_PROFILES["English"])))
    word_budgets = tuple(
        _footage_to_max_words(footage, spec=spec, profile=profile)
        for footage in segment_effective_footage_sec
    )

    beats: list[SpeechBeat] = []
    for index, sentence in enumerate(sentences):
        max_words = _max_words_for_segment_index(index, segment_word_budgets=word_budgets)
        word_count = len(re.findall(r"[\w'-]+", sentence))
        if word_count > max_words:
            raise LongDialogueReplanRequired(
                f"SPEECH_BEAT_EXCEEDS_TARGET_BUDGET: {word_count} words > {max_words} word budget "
                f"for beat {index + 1}",
                unsafe_text=sentence,
            )
        estimated_sec = round(word_count / max(profile.get("normal_wps", 2.65), 0.1), 6)
        beats.append(
            SpeechBeat(
                beat_index=index + 1,
                beat_count=len(sentences),
                speaker_key=turn.speaker_key,
                source_text=sentence,
                model_facing_text=sentence,
                closure="SENTENCE_COMPLETE",
                normalization_kind="PUNCTUATION_ONLY" if was_normalized else "NONE",
                estimated_speech_sec=estimated_sec,
            )
        )
    return tuple(beats)


def reconstruct_speech_beats_lexical_sequence(beats: tuple[SpeechBeat, ...]) -> tuple[str, ...]:
    """Ordered lexical word sequence across all beats -- for the hard
    ``SOURCE_DIALOGUE_LEXICAL_SEQUENCE ==
    CONCATENATED_SPEECH_BEAT_LEXICAL_SEQUENCE`` integrity check. Never
    satisfied via ASR fuzzy matching."""
    words: list[str] = []
    for beat in beats:
        words.extend(re.findall(r"[\w'-]+", beat.source_text.casefold()))
    return tuple(words)


# "hum"/"murmur" are deliberately excluded here (LF2-R4T-F12 live-run
# finding): both are common, legitimate ambient/environmental soundscape
# words ("village hum", "distant murmur of the harbor") with no vocal
# leak in that sense, and this project's own audio_guidance describes
# exactly that kind of coastal ambience. A genuine intentional character
# vocalization (a hum, a murmured word) has its own dedicated, tracked
# field -- LLMClipProposal.intentional_vocal_events -- so it does not need
# catching here; blocking on the bare word only produced false positives
# on valid SILENT ClipSpecs describing background sound.
_VOCAL_LEAK_RE = re.compile(
    r"\b(?:soft\s+)?(?:exhale|inhale|breath(?:e|ing)?|laugh(?:s|ter)?|gasp|grunt|whisper)\b",
    re.IGNORECASE,
)

# LF2-R4T-F15-E: the previous validator caught a small set of physical vocal
# actions but allowed model prose such as "Luca's voice is clear and
# energetic" or "the conversation pace is quick" into a NO_DIALOGUE
# soundscape.  That prose is not ambience: it is an unowned human speech
# instruction and H3 can vocalize it.  Keep environmental ambience such as
# water, wind, footsteps, and explicitly non-human sound descriptions valid;
# reject human speech language here, before it reaches either PromptMaster or
# the model-facing compiler.
_UNOWNED_SPEECH_LANGUAGE_RE = re.compile(
    r"(?:"
    r"\b(?:voice|speech|dialogue|conversation|spoken\s+words?)\b"
    r"|\b(?:speaks?|says?|talks?|talking|speaking|recites?|answers?|replies?)\b"
    r"|\b(?:[A-Z][A-Za-z0-9_-]*)(?:['\u2019]s)?\s+voice\b"
    r")",
    re.IGNORECASE,
)

# Ambient descriptions that use "murmur"/"hum" remain intentionally allowed
# (the F12 contract established these as legitimate environmental language).
# They do not identify an audible human speaker and are not speech instructions.
_AMBIENT_SOUND_WORDS = re.compile(
    r"\b(?:water|wind|sea|harbor|harbour|waves?|surf|traffic|engine|insects?|birds?|crowd|market)\b",
    re.IGNORECASE,
)
_NAMED_VOCAL_EVENT_RE = re.compile(
    r"\b[A-Z][A-Za-z0-9_-]*(?:['\u2019]s)?\s+(?:murmur|murmurs|hum|hums)\b"
)


def validate_silent_text_audio(spec: Any) -> list[str]:
    """Reject vocal instructions hidden in free-form audio for silent Clips."""

    if not getattr(spec, "is_silent", False):
        return []
    audio = str(spec.audio)
    matches = sorted(set(match.group(0).casefold() for match in _VOCAL_LEAK_RE.finditer(audio)))
    speech_matches = sorted(
        set(match.group(0).casefold() for match in _UNOWNED_SPEECH_LANGUAGE_RE.finditer(audio))
    )
    # "murmur" and "hum" are not in _VOCAL_LEAK_RE, but preserve the
    # established ambient exception only when the surrounding text is clearly
    # environmental.  A named/person-directed use remains unowned speech.
    if re.search(r"\b(?:murmur|murmurs?|hum|hums?)\b", audio, re.IGNORECASE) and (
        _NAMED_VOCAL_EVENT_RE.search(audio) or not _AMBIENT_SOUND_WORDS.search(audio)
    ):
        speech_matches.append("unowned murmur/hum")
    matches.extend(speech_matches)
    matches = sorted(set(matches))
    if not matches:
        return []
    return ["SILENT_CONTRACT_SPOKEN_AUDIO_LEAK: " + ", ".join(matches)]


def project_silent_audio(audio: str) -> str:
    """Remove inherited spoken clauses before a silent continuation is built.

    A continuation segment may inherit the preceding Clip's authored
    soundscape. Retaining its spoken clause would make a structurally silent
    segment contradictory even though the segment itself has no turns. Keep
    only clauses that pass the same strict validator and use a neutral
    non-vocal fallback when none remain.
    """
    chunks = [
        chunk.strip()
        for chunk in re.split(r"(?<=[.!?])\s+|;\s*", str(audio))
        if chunk.strip()
    ]
    retained: list[str] = []
    for chunk in chunks:
        probe = type("SilentAudioProbe", (), {"is_silent": True, "audio": chunk})()
        if not validate_silent_text_audio(probe):
            retained.append(chunk)
    return " ".join(retained) or "Environmental ambience and non-vocal foley only."


def execution_audio_summary(spec: Any) -> dict[str, Any]:
    contract = SpeechContract.from_clip_spec(spec)
    return {
        **contract.model_dump(mode="json"),
        "validation_errors": [
            *contract.validate_contract(),
            *validate_silent_text_audio(spec),
        ],
    }
