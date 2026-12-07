"""LF2-R4T-F14-D2 -- first-class multi-turn DialogueArc creative model.

A DialogueArc is a single, richer PLANNING AUTHORITY document: one coherent
multi-speaker, multi-turn exchange, planned once, then executed across the
EXISTING D1/D1R durable continuation state machine
(DialogueContinuationPlanRecord / DialogueContinuationSegmentRecord /
materialize_dialogue_continuation / advance_continuation_after_approval).
This module owns only the creative CONTENT model, its deterministic
structural validators, and the pure segmentation function that packs an
arc's intended turns into Clip-sized segments -- it never persists
anything and never talks to H3/ComfyUI. See
production/dialogue_continuation.py::materialize_dialogue_arc for the one
place this content is handed to the existing durable state machine.

Turn identity is speaker_key only (the existing B2/B3 Speaker/Entity
resolution owns Character <-> voice <-> mouth binding); this module never
invents a second identity scheme and never reasons about screen position.

Backend, not the LLM, is completion authority (see validate_dialogue_arc /
mandatory-point coverage below) -- an LLM-proposed completion_condition is
creative color only.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from itertools import pairwise
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from h3_studio.domain.enums import SpeechRate
from h3_studio.production.speech_contract import (
    DEFAULT_TIMING_PROFILES,
    DialogueBoundaryHint,
    _split_tokens_at_boundary,
    compute_available_speech_seconds,
)

if TYPE_CHECKING:  # P12.13: optional adaptive duration model (no import cycle at runtime)
    from h3_studio.production.adaptive_speech_timing import AdaptiveSpeechDurationModel

SCHEMA_VERSION = "r4t-d2-arc-v1"

_WORD_RE = re.compile(r"\b[\w'-]+\b")


class DialogueArcSilentBeat(BaseModel):
    """LF2-R4T-F14-Q3: an explicit, richly-authored request for a full
    cinematic silent/reaction Clip immediately after this turn -- NOT a
    brief conversational handoff pause (that stays timing metadata on the
    normal Clip boundary; see speech_contract.py's silent_head/tail_sec).
    This is its own real production unit worth zero spoken dialogue: the
    model must give it real creative intent (what is being reacted to, how,
    what the listener does, why it matters) -- never a generic
    backend-boilerplate placeholder. Deliberately narrower than
    DialogueArcSegmentPlan: no segment_index/segment_count/turns/is_final,
    since those are backend-assigned once segmentation happens."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    micro_objective: str = Field(min_length=1, max_length=400)
    performance_intent: str = Field(default="", max_length=400)
    listener_behavior: str = Field(default="", max_length=400)
    subtext: str = Field(default="", max_length=400)
    camera_intent: str = Field(default="", max_length=400)
    expected_handoff: str = Field(default="", max_length=400)
    relationship_delta_target: str = Field(default="", max_length=400)


class DialogueArcTurn(BaseModel):
    """One intended turn in the full arc exchange, backend-typed copy of the
    creative proposal. Identity is speaker_key only -- never screen position."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    order: int = Field(ge=1)
    speaker_key: str = Field(min_length=1, max_length=160)
    text: str = Field(min_length=1, max_length=240)
    speech_rate: SpeechRate | None = None
    subtext: str = Field(default="", max_length=240)
    performance_intent: str = Field(default="", max_length=240)
    listener_reaction_expectation: str = Field(default="", max_length=240)
    semantic_point_id: str | None = Field(default=None, max_length=80)
    utterance_state: Literal["COMPLETE", "INTERRUPTED", "TRAILING_OFF"] = "COMPLETE"
    interrupts_turn_order: int | None = Field(default=None, ge=1)
    boundary_hint: DialogueBoundaryHint | None = None
    # LF2-R4T-F14-Q3: when set, plan_dialogue_arc_segments inserts one
    # full silent/reaction segment immediately after this turn's segment.
    # Never conflated with a brief handoff pause (fractions of a second,
    # timing metadata only) -- this is a whole additional production Clip.
    silent_beat_after: DialogueArcSilentBeat | None = Field(default=None)


class DialogueArcSemanticPoint(BaseModel):
    """A creative obligation the arc must (or may optionally) realize.
    ``mandatory`` is the only field backend completion authority reads;
    everything else is descriptive."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    point_id: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=400)
    mandatory: bool = True


class LLMDialogueArcProposal(BaseModel):
    """LF2-R4T-F14-D2: the CREATIVE proposal shape the LLM may populate on
    LLMClipProposal (planning/schemas.py) when it judges a multi-turn
    exchange is needed, instead of a single Clip's dialogue_turns. This is
    deliberately narrower than DialogueArcPlan -- it carries no
    Clip/segment split (segmentation is backend-computed, see
    plan_dialogue_arc_segments) and no execution syntax. A proposal here is
    creative DATA only; StoryExecutionAuthority-adjacent backend validation
    (validate_dialogue_arc_structure, once segmented) is what actually
    decides whether an arc is materialized."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    participants: tuple[str, ...] = Field(min_length=1, max_length=8)
    turns: tuple[DialogueArcTurn, ...] = Field(min_length=2, max_length=24)
    must_complete_points: tuple[DialogueArcSemanticPoint, ...] = Field(default=(), max_length=8)
    optional_points: tuple[DialogueArcSemanticPoint, ...] = Field(default=(), max_length=8)
    emotional_progression: str = Field(default="", max_length=400)
    relationship_progression: str = Field(default="", max_length=400)
    completion_condition: str = Field(default="", max_length=400)


class DialogueArcSegmentPlan(BaseModel):
    """Enough compact creative intent to compile a production-grade Clip for
    this segment without another full LLM planning call. No H3/backend
    execution syntax (no Subject IDs, slot numbers, node IDs, latent paths,
    model paths) -- this stays creative DATA; the normal backend compiler
    remains execution authority."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    segment_index: int = Field(ge=1)
    segment_count: int = Field(ge=1)
    # LF2-R4T-F14-Q3: min_length relaxed from 1 to 0 so a full silent/
    # reaction segment (is_silent=True) can carry zero spoken turns -- the
    # model_validator below still enforces turns non-empty for every
    # ordinary (non-silent) segment, so this is additive, not a weakening
    # of the existing spoken-content contract.
    turns: tuple[DialogueArcTurn, ...] = Field(min_length=0, max_length=6)
    micro_objective: str = Field(min_length=1, max_length=400)
    performance_intent: str = Field(default="", max_length=400)
    listener_behavior: str = Field(default="", max_length=400)
    subtext: str = Field(default="", max_length=400)
    camera_intent: str = Field(default="", max_length=400)
    expected_handoff: str = Field(default="", max_length=400)
    relationship_delta_target: str = Field(default="", max_length=400)
    estimated_speech_sec: float = Field(ge=0)
    must_complete_point_ids: tuple[str, ...] = Field(default=())
    is_final: bool = False
    # LF2-R4T-F14-Q3: True only for a backend-inserted full silent/reaction
    # beat (see plan_dialogue_arc_segments) -- never set by the LLM
    # directly, never inferred from empty turns alone elsewhere (see
    # dialogue_continuation.py's persistence-layer note on this).
    is_silent: bool = False

    @model_validator(mode="after")
    def _turns_match_silence(self) -> DialogueArcSegmentPlan:
        if self.is_silent and self.turns:
            raise ValueError(
                "DIALOGUE_ARC_SILENT_SEGMENT_HAS_TURNS: a silent segment must carry zero spoken turns"
            )
        if not self.is_silent and not self.turns:
            raise ValueError(
                "DIALOGUE_ARC_ORDINARY_SEGMENT_HAS_NO_TURNS: only is_silent=True segments may be empty"
            )
        if self.is_silent and self.must_complete_point_ids:
            raise ValueError(
                "DIALOGUE_ARC_SILENT_SEGMENT_CANNOT_COVER_MANDATORY_POINT: "
                "a silent segment contributes zero spoken content and must never "
                "be credited with satisfying a mandatory semantic point"
            )
        return self


class DialogueArcPlan(BaseModel):
    """The durable, typed/versioned DialogueArc payload. Persisted under
    DialogueContinuationPlanRecord.allocation_json["dialogue_arc"] -- no new
    table. AUTHORED BASELINE / APPROVED_CANONICAL_CURRENT_STATE remain
    outside this model (they live in StoryMemory / actual_ending_state);
    emotional_progression and relationship_progression here are PLANNED
    ARC PROGRESSION only, never canonical until a segment carrying them is
    actually approved.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = SCHEMA_VERSION
    continuation_id: str = Field(min_length=1)
    beat_id: str = Field(default="")
    source_turns_sha256: str = Field(min_length=64, max_length=64)
    participants: tuple[str, ...] = Field(min_length=1, max_length=8)
    turns: tuple[DialogueArcTurn, ...] = Field(min_length=1)
    must_complete_points: tuple[DialogueArcSemanticPoint, ...] = Field(default=())
    optional_points: tuple[DialogueArcSemanticPoint, ...] = Field(default=())
    # PLANNED future creative structure -- never canonical until approved.
    emotional_progression: str = Field(default="", max_length=400)
    relationship_progression: str = Field(default="", max_length=400)
    estimated_total_runtime_sec: float = Field(ge=0)
    segments: tuple[DialogueArcSegmentPlan, ...] = Field(min_length=1)
    # Creative color only -- see validate_dialogue_arc_structure for the
    # actual backend completion authority (sec.22): the LLM's opinion here
    # is never read as execution truth.
    completion_condition: str = Field(default="", max_length=400)

    @property
    def segment_count(self) -> int:
        return len(self.segments)

    @model_validator(mode="after")
    def _segment_count_matches(self) -> DialogueArcPlan:
        for segment in self.segments:
            if segment.segment_count != len(self.segments):
                raise ValueError("DIALOGUE_ARC_SEGMENT_COUNT_MISMATCH")
        return self


def dialogue_arc_source_hash(turns: tuple[DialogueArcTurn, ...]) -> str:
    payload = "\n".join(f"{turn.order}:{turn.speaker_key}:{turn.text}" for turn in turns)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate_dialogue_arc_structure(arc: DialogueArcPlan) -> tuple[str, ...]:
    """Deterministic backend structural validation -- never trust LLM say-so.

    This is also where backend completion authority (sec.22) is structurally
    guaranteed: an arc is only accepted if every MANDATORY semantic point is
    realized by some real turn that lives inside some real segment at or
    before the final segment. Given that guarantee, "final segment approved"
    (the existing advance_continuation_after_approval behavior, unmodified)
    is already equivalent to "every mandatory point approved" -- no new
    completion-time logic is required.
    """
    errors: list[str] = []

    known_speakers = set(arc.participants)
    for turn in arc.turns:
        if turn.speaker_key not in known_speakers:
            errors.append(f"DIALOGUE_ARC_UNKNOWN_SPEAKER: {turn.speaker_key}")

    orders = [turn.order for turn in arc.turns]
    if orders != sorted(orders) or len(set(orders)) != len(orders):
        errors.append("DIALOGUE_ARC_TURN_ORDER_INVALID")
    by_order = {turn.order: turn for turn in arc.turns}
    for turn in arc.turns:
        if turn.interrupts_turn_order is None:
            continue
        target = by_order.get(turn.interrupts_turn_order)
        if target is None or target.order >= turn.order:
            errors.append("DIALOGUE_ARC_INTERRUPTION_TARGET_INVALID")
        elif target.speaker_key == turn.speaker_key:
            errors.append("DIALOGUE_ARC_INTERRUPTION_SAME_SPEAKER")
        elif target.utterance_state not in {"INTERRUPTED", "TRAILING_OFF"}:
            errors.append("DIALOGUE_ARC_INTERRUPTION_TARGET_NOT_UNFINISHED")

    seen_normalized: dict[str, int] = {}
    for turn in arc.turns:
        key = " ".join(turn.text.casefold().split())
        seen_normalized[key] = seen_normalized.get(key, 0) + 1
    duplicates = [text for text, count in seen_normalized.items() if count > 1]
    if duplicates:
        errors.append("DIALOGUE_ARC_DUPLICATE_TURN_TEXT")

    # A single long turn may legitimately be split across two adjacent
    # segments (plan_dialogue_arc_segments, natural-boundary splitting) --
    # its pieces keep the SAME order, so segment coverage is checked as a
    # SET (no missing order, no foreign/future order) rather than a strict
    # multiset, and genuine duplication/leakage is caught separately below
    # by reconstructing each order's full text from its segment fragments
    # and requiring an EXACT match against the original turn -- a real
    # leaked/duplicated repeat of a whole turn fails this reconstruction
    # (e.g. "text text" != "text"), while a legitimate split passes it.
    segment_turn_orders: list[int] = []
    fragments_by_order: dict[int, list[str]] = {}
    for segment in arc.segments:
        for turn in segment.turns:
            segment_turn_orders.append(turn.order)
            fragments_by_order.setdefault(turn.order, []).append(turn.text)
    if set(segment_turn_orders) != set(orders):
        errors.append("DIALOGUE_ARC_SEGMENT_TURN_COVERAGE_MISMATCH")
    text_by_order = {turn.order: turn.text for turn in arc.turns}
    for order, fragments in fragments_by_order.items():
        original = text_by_order.get(order)
        # P12.13: a CJK turn is split between characters, so the exact original is the DIRECT concatenation of
        # its fragments; word languages keep the space-joined reconstruction.  Either way the full original
        # text must come back byte for byte - a leaked or duplicated fragment still fails.
        if original is not None and original not in {" ".join(fragments), "".join(fragments)}:
            errors.append(f"DIALOGUE_ARC_FUTURE_TURN_LEAK: order {order}")

    if arc.segments and not arc.segments[-1].is_final:
        errors.append("DIALOGUE_ARC_FINAL_SEGMENT_NOT_MARKED")
    if sum(1 for segment in arc.segments if segment.is_final) != 1:
        errors.append("DIALOGUE_ARC_MULTIPLE_OR_NO_FINAL_SEGMENT")

    mandatory_ids = {point.point_id for point in arc.must_complete_points}
    covered_ids: set[str] = set()
    for segment in arc.segments:
        covered_ids.update(segment.must_complete_point_ids)
    missing_mandatory = mandatory_ids - covered_ids
    if missing_mandatory:
        errors.append("DIALOGUE_ARC_MANDATORY_POINT_NOT_COVERED: " + ",".join(sorted(missing_mandatory)))

    known_point_ids = mandatory_ids | {point.point_id for point in arc.optional_points}
    for segment in arc.segments:
        for point_id in segment.must_complete_point_ids:
            if point_id not in known_point_ids:
                errors.append(f"DIALOGUE_ARC_UNKNOWN_SEMANTIC_POINT: {point_id}")

    if arc.source_turns_sha256 != dialogue_arc_source_hash(arc.turns):
        errors.append("DIALOGUE_ARC_SOURCE_HASH_MISMATCH")

    return tuple(dict.fromkeys(errors))


def _estimate_turn_speech_sec(text: str, *, wps: float) -> float:
    words = len(_WORD_RE.findall(text))
    return round(words / max(wps, 0.1), 6)


def _join_deduped(values: Iterable[str], *, max_length: int = 400) -> str:
    joined = "; ".join(dict.fromkeys(v for v in values if v))
    return joined if len(joined) <= max_length else joined[: max_length - 1].rstrip() + "…"


def _make_segment_plan(
    current: tuple[DialogueArcTurn, ...],
    *,
    speech_sec: float,
    segment_index: int,
    must_complete_points: tuple[DialogueArcSemanticPoint, ...],
    relationship_progression: str,
    is_final: bool,
) -> DialogueArcSegmentPlan:
    """Shared by the legacy and the adaptive packer: one segment's direction fields are derived from
    the ACTUAL turns landing in it (never generic filler when real Arc/turn data exists)."""
    covered = tuple(dict.fromkeys(turn.semantic_point_id for turn in current if turn.semantic_point_id))
    must_ids = {point.point_id for point in must_complete_points}
    performance_intent = _join_deduped((turn.performance_intent for turn in current), max_length=400)
    listener_behavior = _join_deduped((turn.listener_reaction_expectation for turn in current), max_length=400)
    subtext = _join_deduped((turn.subtext for turn in current), max_length=400)
    micro_objective = performance_intent[:400] or "Continue the exchange toward its intended purpose."
    return DialogueArcSegmentPlan(
        segment_index=segment_index,
        segment_count=1,  # patched by the caller once the total is known
        turns=tuple(current),
        micro_objective=micro_objective,
        performance_intent=performance_intent,
        listener_behavior=listener_behavior,
        subtext=subtext,
        relationship_delta_target=relationship_progression,
        estimated_speech_sec=speech_sec,
        must_complete_point_ids=tuple(pid for pid in covered if pid in must_ids),
        is_final=is_final,
    )


def _silent_segment_plan(beat: DialogueArcSilentBeat, *, segment_index: int, footage_sec: float, is_final: bool) -> DialogueArcSegmentPlan:
    return DialogueArcSegmentPlan(
        segment_index=segment_index,
        segment_count=1,
        turns=(),
        is_silent=True,
        micro_objective=beat.micro_objective,
        performance_intent=beat.performance_intent,
        listener_behavior=beat.listener_behavior,
        subtext=beat.subtext,
        camera_intent=beat.camera_intent,
        expected_handoff=beat.expected_handoff,
        relationship_delta_target=beat.relationship_delta_target,
        estimated_speech_sec=float(footage_sec),
        must_complete_point_ids=(),
        is_final=is_final,
    )


def _adaptive_cut(tokens: Sequence[str], fit: int) -> int:
    """How many leading tokens go into this segment: the strongest natural boundary (the same tier order
    the legacy splitter uses: sentence > strong clause > weak clause) among the LAST half of the tokens
    that fit, else exactly ``fit``.  Never fewer than half (min 2) so a tiny early boundary cannot
    fragment a line into one-word Clips."""
    from h3_studio.production.adaptive_speech_timing import alias_tokens_for_boundary
    from h3_studio.production.speech_contract import _BOUNDARY_TIERS

    if fit >= len(tokens):
        return len(tokens)
    alias = alias_tokens_for_boundary(tokens)
    floor = min(fit, max(2, -(-fit // 2)))
    for tier in _BOUNDARY_TIERS:
        for cand in range(fit, floor - 1, -1):
            if tier.search(alias[cand - 1]):
                return cand
    return max(1, fit)


def _avoid_orphan_tail(tokens: Sequence[str], take: int) -> int:
    """Do not strand a single trailing token as its own Clip's dialogue when one fewer token still
    leaves a >=2-token head (cosmetic; the split itself stays lossless either way)."""
    return take - 1 if len(tokens) - take == 1 and take > 2 else take


def _plan_dialogue_arc_segments_adaptive(
    turns: tuple[DialogueArcTurn, ...],
    *,
    must_complete_points: tuple[DialogueArcSemanticPoint, ...],
    effective_new_footage_sec: float,
    footage_schedule: Sequence[float] | None,
    model: AdaptiveSpeechDurationModel,
    language: str,
    turn_delivery: Mapping[int, str] | None,
    camera_movement: bool,
    silent_head_sec: float,
    silent_tail_sec: float,
    relationship_progression: str,
    headroom_sec: float = 0.0,
) -> tuple[DialogueArcSegmentPlan, ...]:
    """The pre-existing packing contract (prefer breaking BETWEEN turns, then at the natural-boundary
    hierarchy, never mid-word, never silently overflow a Clip), evaluated with the adaptive SAFE
    duration and Studio's authoritative available-speech formula for THAT segment's footage."""
    from h3_studio.production.adaptive_speech_timing import (
        delivery_from_speech_rate,
        join_tokens,
        tokenize_for_split,
    )

    schedule = tuple(float(x) for x in footage_schedule) if footage_schedule else (float(effective_new_footage_sec),)

    def footage(segment_zero_based: int) -> float:
        return schedule[min(segment_zero_based, len(schedule) - 1)]

    def lang_of(text: str) -> str:
        return model.resolve_language(text, None if language in ("auto", "") else language)

    def delivery_of(turn: DialogueArcTurn) -> str:
        return (turn_delivery or {}).get(turn.order) or delivery_from_speech_rate(turn.speech_rate)

    segments: list[DialogueArcSegmentPlan] = []
    current: list[DialogueArcTurn] = []

    def safe_of(turn: DialogueArcTurn) -> float:
        return model.estimate_text(turn.text, turn.speaker_key, delivery=delivery_of(turn), language=lang_of(turn.text)).safe_duration_sec

    def expected_of(turn: DialogueArcTurn) -> float:
        return model.estimate_text(turn.text, turn.speaker_key, delivery=delivery_of(turn), language=lang_of(turn.text)).expected_duration_sec

    def available(items: Sequence[DialogueArcTurn]) -> float:
        handoffs = sum(1 for a, b in pairwise(items) if a.speaker_key != b.speaker_key)
        return compute_available_speech_seconds(
            footage(len(segments)),
            silent_head_sec=silent_head_sec,
            silent_tail_sec=silent_tail_sec,
            handoff_count=handoffs,
            has_turns=bool(items),
            has_camera_movement=camera_movement,
        )

    def fits(items: Sequence[DialogueArcTurn]) -> bool:
        # P12.14 headroom: keep ``headroom_sec`` of unused safe time (production candidate policy); 0 = unchanged.
        return sum(safe_of(t) for t in items) + (headroom_sec if items else 0.0) <= available(items) + 1e-6

    def flush(is_final: bool) -> None:
        if not current:
            return
        segments.append(
            _make_segment_plan(
                tuple(current),
                speech_sec=round(sum(expected_of(t) for t in current), 6),
                segment_index=len(segments) + 1,
                must_complete_points=must_complete_points,
                relationship_progression=relationship_progression,
                is_final=is_final,
            )
        )
        current.clear()

    for turn in turns:
        if current and not fits([*current, turn]):
            flush(is_final=False)
        if fits([*current, turn]):
            current.append(turn)
        else:
            # Even alone it does not fit one Clip: split its OWN text, never losing or rewriting a word.
            lang = lang_of(turn.text)
            delivery = delivery_of(turn)
            remaining = tokenize_for_split(turn.text, lang)
            pieces: list[str] = []
            while remaining:
                budget = compute_available_speech_seconds(
                    footage(len(segments)),
                    silent_head_sec=silent_head_sec,
                    silent_tail_sec=silent_tail_sec,
                    handoff_count=0,
                    has_turns=True,
                    has_camera_movement=camera_movement,
                )
                fit = model.max_tokens_fitting(remaining, turn.speaker_key, delivery, lang, budget - headroom_sec)
                if fit == 0 and headroom_sec:
                    fit = model.max_tokens_fitting(remaining, turn.speaker_key, delivery, lang, budget)   # headroom is a preference, never a reason to lose text
                if fit == 0:
                    model.diagnostics.setdefault("oversized_atoms", []).append({"order": turn.order, "token": remaining[0], "budget_sec": round(budget, 3)})
                    fit = 1  # always progress; REPLAN_REQUIRED is reported by the timing assessment
                take = _avoid_orphan_tail(remaining, _adaptive_cut(remaining, fit))
                pieces.append(join_tokens(remaining[:take], lang))
                remaining = remaining[take:]
                if remaining:
                    # this piece closes its own segment (the next piece starts a new, later Clip)
                    last = False
                else:
                    last = True
                piece_turn = turn.model_copy(
                    update={
                        "text": pieces[-1],
                        "silent_beat_after": None,
                        "utterance_state": turn.utterance_state if last else "COMPLETE",
                        "interrupts_turn_order": turn.interrupts_turn_order if last else None,
                        "boundary_hint": turn.boundary_hint if last else None,
                    }
                )
                current.append(piece_turn)
                if not last:
                    flush(is_final=False)
        if turn.silent_beat_after is not None:
            flush(is_final=False)
            segments.append(_silent_segment_plan(turn.silent_beat_after, segment_index=len(segments) + 1, footage_sec=footage(len(segments)), is_final=False))
    flush(is_final=True)
    if segments and not segments[-1].is_final:
        segments[-1] = segments[-1].model_copy(update={"is_final": True})
    total = len(segments)
    return tuple(segment.model_copy(update={"segment_count": total}) for segment in segments)


def plan_dialogue_arc_segments(
    turns: tuple[DialogueArcTurn, ...],
    *,
    must_complete_points: tuple[DialogueArcSemanticPoint, ...],
    optional_points: tuple[DialogueArcSemanticPoint, ...],
    effective_new_footage_sec: float,
    language: str = "English",
    timing_profiles: dict[str, dict[str, float]] | None = None,
    handoff_allowance_sec: float = 0.35,
    non_speech_action_allowance_sec: float = 0.65,
    relationship_progression: str = "",
    duration_model: AdaptiveSpeechDurationModel | None = None,
    footage_schedule: Sequence[float] | None = None,
    turn_delivery: Mapping[int, str] | None = None,
    camera_movement: bool = False,
    silent_head_sec: float = 0.0,
    silent_tail_sec: float = 0.0,
    headroom_sec: float = 0.0,
) -> tuple[DialogueArcSegmentPlan, ...]:
    """Pack an arc's ordered turns into Clip-sized segments.

    P12.13: with ``duration_model`` set the SAME packing contract is evaluated with the adaptive,
    language/speaker/delivery-aware SAFE duration against Studio's own
    ``compute_available_speech_seconds`` and a per-segment ``footage_schedule`` (e.g. START 5.167 s,
    then CONTINUE 4.25 s).  Without it (default) behaviour is byte-for-byte the pre-existing
    words/wps packing.

    Prefers breaking BETWEEN turns (a naturally stronger boundary than any
    punctuation split) over splitting inside one turn's text; a single turn
    that alone exceeds one segment's budget is split at the same
    sentence-first natural-boundary hierarchy speech_contract.py uses for
    D1's single-line continuation (never mid-word).
    """
    if duration_model is not None:
        return _plan_dialogue_arc_segments_adaptive(
            turns,
            must_complete_points=must_complete_points,
            effective_new_footage_sec=effective_new_footage_sec,
            footage_schedule=footage_schedule,
            model=duration_model,
            language=language,
            turn_delivery=turn_delivery,
            camera_movement=camera_movement,
            silent_head_sec=silent_head_sec,
            silent_tail_sec=silent_tail_sec,
            relationship_progression=relationship_progression,
            headroom_sec=headroom_sec,
        )
    profiles = timing_profiles or DEFAULT_TIMING_PROFILES
    profile = profiles.get(language, profiles.get("English", DEFAULT_TIMING_PROFILES["English"]))
    wps = float(profile.get("normal_wps", 2.65))

    segments: list[DialogueArcSegmentPlan] = []
    current: list[DialogueArcTurn] = []
    current_budget_used = 0.0

    def _segment_budget(handoffs_in_segment: int, has_turns: bool) -> float:
        return max(
            0.0,
            float(effective_new_footage_sec)
            - handoff_allowance_sec * handoffs_in_segment
            - (non_speech_action_allowance_sec if has_turns else 0.0),
        )

    def _flush(is_final: bool) -> None:
        if not current:
            return
        speech_sec = round(sum(_estimate_turn_speech_sec(turn.text, wps=wps) for turn in current), 6)
        segments.append(
            _make_segment_plan(
                tuple(current),
                speech_sec=speech_sec,
                segment_index=len(segments) + 1,
                must_complete_points=must_complete_points,
                relationship_progression=relationship_progression,
                is_final=is_final,
            )
        )
        current.clear()
        nonlocal current_budget_used
        current_budget_used = 0.0

    def _flush_silent_beat(beat: DialogueArcSilentBeat, *, is_final: bool) -> None:
        # LF2-R4T-F14-Q3: a full production Clip's worth of runtime, NOT the
        # small non_speech_action_allowance_sec (that constant stays
        # reserved for a brief WITHIN-segment pause budget) -- a silent Arc
        # beat is its own real Candidate using the same START/CONTINUE
        # effective-duration geometry as any other Clip.
        segments.append(
            DialogueArcSegmentPlan(
                segment_index=len(segments) + 1,
                segment_count=1,  # patched below once total is known
                turns=(),
                is_silent=True,
                micro_objective=beat.micro_objective,
                performance_intent=beat.performance_intent,
                listener_behavior=beat.listener_behavior,
                subtext=beat.subtext,
                camera_intent=beat.camera_intent,
                expected_handoff=beat.expected_handoff,
                relationship_delta_target=beat.relationship_delta_target,
                estimated_speech_sec=float(effective_new_footage_sec),
                must_complete_point_ids=(),
                is_final=is_final,
            )
        )

    for turn in turns:
        turn_sec = _estimate_turn_speech_sec(turn.text, wps=wps)
        prospective_handoffs = sum(1 for left, right in pairwise(current) if left.speaker_key != right.speaker_key)
        if current and current[-1].speaker_key != turn.speaker_key:
            prospective_handoffs += 1
        budget = _segment_budget(prospective_handoffs, True)
        if current and (current_budget_used + turn_sec) > budget:
            _flush(is_final=False)
        # A single turn longer than one whole segment's budget must still
        # land somewhere -- split its own text at the natural-boundary
        # hierarchy rather than ever silently overflowing a Clip.
        solo_budget = _segment_budget(0, True)
        if turn_sec > solo_budget and solo_budget > 0:
            max_words = max(1, int(solo_budget * wps))
            pieces = _split_tokens_at_boundary(turn.text.split(), max_words)
            for piece_index, piece_text in enumerate(pieces):
                is_last_piece = piece_index == len(pieces) - 1
                piece_turn = turn.model_copy(
                    update={
                        "text": piece_text,
                        "silent_beat_after": None,
                        "utterance_state": turn.utterance_state if is_last_piece else "COMPLETE",
                        "interrupts_turn_order": turn.interrupts_turn_order if is_last_piece else None,
                        "boundary_hint": turn.boundary_hint if is_last_piece else None,
                    }
                )
                current.append(piece_turn)
                current_budget_used += _estimate_turn_speech_sec(piece_text, wps=wps)
                if piece_index < len(pieces) - 1:
                    _flush(is_final=False)
        else:
            current.append(turn)
            current_budget_used += turn_sec
        if turn.silent_beat_after is not None:
            # LF2-R4T-F14-Q3: the silent beat must immediately follow THIS
            # turn's own segment in order -- close the current segment now
            # (even if more turns would otherwise still fit its budget)
            # rather than letting a later turn's content land ahead of it.
            _flush(is_final=False)
            _flush_silent_beat(turn.silent_beat_after, is_final=False)
    _flush(is_final=True)
    if segments and not segments[-1].is_final:
        segments[-1] = segments[-1].model_copy(update={"is_final": True})

    total = len(segments)
    return tuple(segment.model_copy(update={"segment_count": total}) for segment in segments)


def build_dialogue_arc_plan(
    *,
    continuation_id: str,
    beat_id: str = "",
    participants: tuple[str, ...],
    turns: tuple[DialogueArcTurn, ...],
    must_complete_points: tuple[DialogueArcSemanticPoint, ...] = (),
    optional_points: tuple[DialogueArcSemanticPoint, ...] = (),
    emotional_progression: str = "",
    relationship_progression: str = "",
    completion_condition: str = "",
    effective_new_footage_sec: float,
    language: str = "English",
    duration_model: AdaptiveSpeechDurationModel | None = None,
    footage_schedule: Sequence[float] | None = None,
    turn_delivery: Mapping[int, str] | None = None,
    camera_movement: bool = False,
    silent_head_sec: float = 0.0,
    silent_tail_sec: float = 0.0,
    headroom_sec: float = 0.0,
) -> DialogueArcPlan:
    """Pure creative-planning-time construction: segment the full intended
    turn sequence and assemble the durable, typed DialogueArc payload. Never
    persists anything -- see materialize_dialogue_arc for that."""
    segments = plan_dialogue_arc_segments(
        turns,
        must_complete_points=must_complete_points,
        optional_points=optional_points,
        effective_new_footage_sec=effective_new_footage_sec,
        language=language,
        relationship_progression=relationship_progression,
        duration_model=duration_model,
        footage_schedule=footage_schedule,
        turn_delivery=turn_delivery,
        camera_movement=camera_movement,
        silent_head_sec=silent_head_sec,
        silent_tail_sec=silent_tail_sec,
        headroom_sec=headroom_sec,
    )
    total_runtime = round(sum(segment.estimated_speech_sec for segment in segments), 6)
    return DialogueArcPlan(
        continuation_id=continuation_id,
        beat_id=beat_id,
        source_turns_sha256=dialogue_arc_source_hash(turns),
        participants=participants,
        turns=turns,
        must_complete_points=must_complete_points,
        optional_points=optional_points,
        emotional_progression=emotional_progression,
        relationship_progression=relationship_progression,
        estimated_total_runtime_sec=total_runtime,
        segments=segments,
        completion_condition=completion_condition,
    )


def drop_optional_turns_to_fit(
    turns: tuple[DialogueArcTurn, ...],
    *,
    optional_points: tuple[DialogueArcSemanticPoint, ...],
    max_total_speech_sec: float,
    language: str = "English",
) -> tuple[DialogueArcTurn, ...]:
    """sec.21/24: before an arc is activated, drop OPTIONAL-point-realizing
    turns (never a turn realizing a mandatory point, and never a turn
    realizing no point at all -- those are structural connective tissue)
    until the estimated total fits, or until no optional turns remain.
    Never truncates after the arc is already ACTIVE (sec.24's "do not
    truncate mandatory dialogue after the arc is already active" is
    satisfied structurally: this function is only ever called before
    materialize_dialogue_arc, which is the sole point an arc becomes ACTIVE).
    """
    profile = DEFAULT_TIMING_PROFILES.get(language, DEFAULT_TIMING_PROFILES["English"])
    wps = float(profile.get("normal_wps", 2.65))
    optional_ids = {point.point_id for point in optional_points}
    kept = list(turns)

    def _total() -> float:
        return sum(_estimate_turn_speech_sec(turn.text, wps=wps) for turn in kept)

    for turn in list(kept):
        if _total() <= max_total_speech_sec:
            break
        if turn.semantic_point_id in optional_ids:
            kept.remove(turn)
    return tuple(kept)
