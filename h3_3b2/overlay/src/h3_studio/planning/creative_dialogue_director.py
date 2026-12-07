"""P12.13 -- Cydonia Creative Dialogue Director: typed Creative Proposal -> EXISTING DialogueArc.

Cydonia (LLM) supplies CREATIVE intent only: the whole multi-speaker dialogue, per-turn delivery/intent,
semantic split preferences, silence/reaction needs, an estimate of clips needed and a SPECULATIVE future.
Studio keeps authority: this module never allocates Clips itself.  It

  1. validates the proposal (no empty / duplicated / foreign-speaker lines),
  2. normalises + pre-splits over-long turns into <=240-char same-speaker sub-turns at the best semantic
     boundary (author-preferred phrase > sentence > clause > word), losslessly and traceably,
  3. hands the sub-turns to the EXISTING ``build_dialogue_arc_plan`` (D2 allocator, adaptive branch),
  4. re-validates with ``validate_dialogue_arc_structure`` and assesses every segment with the adaptive
     duration model against Studio's ``compute_available_speech_seconds``,
  5. builds an additive sidecar (``allocation_json["creative_director"]``) - no new table, no migration.

An LLM-suggested delivery never bypasses feasibility: ``AdaptiveSpeechDurationModel`` clamps it to the
Owner-controlled voice pace config and to the production gate's own rate (see adaptive_speech_timing).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from h3_studio.domain.enums import SpeechRate
from h3_studio.production.adaptive_speech_timing import (
    DELIVERY_MODIFIERS,
    AdaptiveSpeechDurationModel,
    coerce_delivery,
    detect_language,
)
from h3_studio.production.dialogue_arc import (
    DialogueArcPlan,
    DialogueArcSemanticPoint,
    DialogueArcSilentBeat,
    DialogueArcTurn,
    build_dialogue_arc_plan,
    validate_dialogue_arc_structure,
)

SIDECAR_KEY = "creative_director"
SIDECAR_SCHEMA = "p12-13-creative-director-v1"
MAX_TURN_CHARS = 240
START_NEW_FOOTAGE_SEC = 124 / 24  # 5.1667
CONTINUE_NEW_FOOTAGE_SEC = (124 - 22) / 24  # 4.25
_SENTENCE_END = re.compile(r"(?<=[.!?…。！？])\s*")
_CLAUSE_END = re.compile(r"(?<=[,;:—–、，；：])\s*")
_CJK = re.compile(r"[぀-ヿ㐀-鿿가-힯]")


class DirectorTurn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    speaker_key: str = Field(min_length=1, max_length=160)
    text: str = Field(min_length=1, max_length=2000)
    delivery: str = Field(default="NORMAL", max_length=40)  # a SUGGESTION; coerced + clamped by Studio
    intent: str = Field(default="", max_length=240)
    emotion: str = Field(default="", max_length=120)
    allow_cross_clip: bool = True
    preferred_split_phrases: tuple[str, ...] = Field(default=(), max_length=6)
    pause_after_sec: float = Field(default=0.0, ge=0.0, le=1.5)
    nonverbal_sec: float = Field(default=0.0, ge=0.0, le=2.0)
    semantic_point_id: str | None = Field(default=None, max_length=80)
    utterance_state: Literal["COMPLETE", "INTERRUPTED", "TRAILING_OFF"] = "COMPLETE"
    silent_beat_after: DialogueArcSilentBeat | None = None
    speculative: bool = False

    @field_validator("text")
    @classmethod
    def _normalise(cls, value: str) -> str:
        collapsed = " ".join(value.split())
        if not collapsed:
            raise ValueError("EMPTY_TEXT")
        return collapsed


class CreativeDialogueProposal(BaseModel):
    """Typed Creative Proposal returned by Cydonia (JSON-schema constrained)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    participants: tuple[str, ...] = Field(min_length=1, max_length=8)
    turns: tuple[DirectorTurn, ...] = Field(min_length=1, max_length=64)
    must_complete_points: tuple[DialogueArcSemanticPoint, ...] = Field(default=(), max_length=8)
    optional_points: tuple[DialogueArcSemanticPoint, ...] = Field(default=(), max_length=8)
    estimated_clips_needed: int = Field(default=0, ge=0, le=64)
    beat_completion_conditions: tuple[str, ...] = Field(default=(), max_length=8)
    speculative_future: tuple[str, ...] = Field(default=(), max_length=12)  # intent text ONLY, never canon
    emotional_progression: str = Field(default="", max_length=400)
    relationship_progression: str = Field(default="", max_length=400)
    completion_condition: str = Field(default="", max_length=400)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(json.dumps(self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# Production candidate headroom: minimum UNUSED safe speech seconds a spoken segment should keep.  A preference the
# allocator honours by splitting at semantic boundaries / adding Clips - never by changing pace, text or H3 frames.
HEADROOM_PROFILES: dict[str, float] = {"OFF": 0.0, "STANDARD": 0.30, "CONSERVATIVE": 0.60}


@dataclass
class SourceTurnTrace:
    source_index: int
    speaker_key: str
    source_text: str
    source_text_sha256: str
    orders: list[int] = field(default_factory=list)
    split_kind: str = "NONE"  # NONE | AUTHOR_PHRASE | SENTENCE | CLAUSE | WORD | CHAR


@dataclass
class DirectorCompileResult:
    ok: bool
    errors: tuple[str, ...]
    arc_plan: DialogueArcPlan | None
    sidecar: dict[str, Any]
    traces: list[SourceTurnTrace]
    timing_records: list[dict[str, Any]]


# ---------------------------------------------------------------- wire schema (what is sent to llama.cpp)
WIRE_SCHEMA_VERSION = "p12-14-2-wire-v1"
# llama.cpp turns every ``maxLength``/``maxItems`` into a GBNF repetition (``char{1,N}``) and REFUSES a grammar whose
# repetition count reaches 2000 ("number of rules that are going to be repeated ... exceeds sane defaults"); the server then
# silently generates WITHOUT any grammar.  The wire schema therefore carries structure only (types, required keys, enums,
# minLength/minItems of 1); every length/size limit stays enforced by the Studio pydantic model after generation.
_WIRE_DROP = {"maxLength", "maxItems", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "title", "default", "description", "examples", "$defs", "definitions", "format", "pattern"}


def build_wire_schema(model_schema: dict[str, Any]) -> dict[str, Any]:
    """Deterministic, ref-free, repetition-free JSON schema for constrained decoding, derived from the Studio model schema."""
    defs = model_schema.get("$defs", {})

    def resolve(node: Any, depth: int = 0) -> Any:
        if depth > 12:
            raise ValueError("WIRE_SCHEMA_REF_DEPTH")
        if isinstance(node, list):
            return [resolve(x, depth) for x in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return resolve(defs[node["$ref"].rsplit("/", 1)[-1]], depth + 1)
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                out[key] = {
                    name: resolve(field_schema, depth)
                    for name, field_schema in value.items()
                }
                continue
            if key in _WIRE_DROP:
                continue
            if key in ("minLength", "minItems"):
                out[key] = min(int(value), 1)
                continue
            if key == "anyOf":
                options = [resolve(x, depth) for x in value]
                options = [o for o in options if o != {"type": "null"}]
                out.update(options[0] if len(options) == 1 else {"anyOf": options})
                continue
            out[key] = resolve(value, depth)
        return out

    wire = resolve(model_schema)
    wire["additionalProperties"] = False
    # delivery is a free string in the model (unknown labels coerce to NORMAL); on the wire the model may only SUGGEST a known profile.
    wire["properties"]["turns"]["items"]["properties"]["delivery"]["enum"] = list(DELIVERY_MODIFIERS)
    return wire


# ---------------------------------------------------------------- splitting (pre-split only; the
# allocator itself stays the single Clip-boundary authority)

def _joiner(text: str) -> str:
    return "" if _CJK.search(text) and " " not in text else " "


def _cut_points(text: str, pattern: re.Pattern[str]) -> list[str]:
    parts = [p for p in pattern.split(text) if p]
    return parts


def _greedy_pack(parts: Sequence[str], joiner: str, limit: int) -> list[str] | None:
    """Pack consecutive parts into chunks <= limit; None if one part alone exceeds it."""
    chunks: list[str] = []
    cur = ""
    for part in parts:
        if len(part) > limit:
            return None
        cand = part if not cur else cur + joiner + part
        if len(cand) <= limit:
            cur = cand
        else:
            chunks.append(cur)
            cur = part
    if cur:
        chunks.append(cur)
    return chunks


def split_long_turn(text: str, preferred: Sequence[str] = (), limit: int = MAX_TURN_CHARS) -> tuple[list[str], str]:
    """Lossless split of ONE turn: ``joiner.join(chunks) == text``.  Returns (chunks, kind)."""
    if len(text) <= limit:
        return [text], "NONE"
    joiner = _joiner(text)
    # 1. author-preferred phrase ends (each preferred phrase ends a chunk when it occurs in the text)
    marks = sorted({text.find(p) + len(p) for p in preferred if p and p in text})
    if marks:
        pieces, prev = [], 0
        for m in marks:
            if m < len(text):
                pieces.append(text[prev:m].strip())
                prev = m
        pieces.append(text[prev:].strip())
        pieces = [p for p in pieces if p]
        chunks = _greedy_pack(pieces, joiner, limit)
        if chunks and len(chunks) > 1 and joiner.join(chunks) == text:
            return chunks, "AUTHOR_PHRASE"
    for pattern, kind in ((_SENTENCE_END, "SENTENCE"), (_CLAUSE_END, "CLAUSE")):
        pieces = _cut_points(text, pattern)
        # re-attach: the regex consumed whitespace only, punctuation stays in the left piece
        chunks = _greedy_pack(pieces, joiner, limit)
        if chunks and len(chunks) > 1 and joiner.join(chunks) == text:
            return chunks, kind
    if joiner == " ":
        words = text.split(" ")
        chunks = _greedy_pack(words, " ", limit)
        if chunks and " ".join(chunks) == text:
            return chunks, "WORD"
    chunks = [text[i : i + limit] for i in range(0, len(text), limit)]
    return chunks, "CHAR"


# ---------------------------------------------------------------- compile

def compile_director_proposal(
    proposal: CreativeDialogueProposal,
    *,
    continuation_id: str,
    duration_model: AdaptiveSpeechDurationModel,
    first_clip_kind: str = "START",
    language: str = "auto",
    camera_movement: bool = False,
    silent_head_sec: float = 0.0,
    silent_tail_sec: float = 0.0,
    beat_id: str = "",
    headroom_profile: str = "STANDARD",
    min_headroom_sec: float | None = None,
) -> DirectorCompileResult:
    errors: list[str] = []
    if headroom_profile not in HEADROOM_PROFILES:
        return DirectorCompileResult(False, (f"DIRECTOR_UNKNOWN_HEADROOM_PROFILE: {headroom_profile}",), None, {}, [], [])
    headroom = HEADROOM_PROFILES[headroom_profile] if min_headroom_sec is None else float(min_headroom_sec)
    if headroom < 0 or headroom > 1.5:
        return DirectorCompileResult(False, ("DIRECTOR_HEADROOM_OUT_OF_RANGE",), None, {}, [], [])
    participants = tuple(dict.fromkeys(proposal.participants))
    seen_norm: dict[str, int] = {}
    for idx, turn in enumerate(proposal.turns, 1):
        if turn.speaker_key not in participants:
            errors.append(f"DIRECTOR_UNKNOWN_SPEAKER: turn {idx} {turn.speaker_key}")
        key = turn.text.casefold()
        if key in seen_norm:
            errors.append(f"DIRECTOR_DUPLICATE_LINE: turns {seen_norm[key]} and {idx}")
        seen_norm.setdefault(key, idx)
    lang = detect_language(" ".join(t.text for t in proposal.turns)) if language == "auto" else language
    point_ids = {p.point_id for p in proposal.must_complete_points} | {p.point_id for p in proposal.optional_points}
    for idx, turn in enumerate(proposal.turns, 1):
        if turn.semantic_point_id and turn.semantic_point_id not in point_ids:
            errors.append(f"DIRECTOR_UNKNOWN_SEMANTIC_POINT: turn {idx} {turn.semantic_point_id}")
    for point in proposal.must_complete_points:
        if not any(t.semantic_point_id == point.point_id for t in proposal.turns):
            errors.append(f"DIRECTOR_MANDATORY_POINT_HAS_NO_TURN: {point.point_id}")

    arc_turns: list[DialogueArcTurn] = []
    delivery_by_order: dict[int, str] = {}
    traces: list[SourceTurnTrace] = []
    order = 0
    for idx, turn in enumerate(proposal.turns, 1):
        chunks, kind = split_long_turn(turn.text, turn.preferred_split_phrases)
        trace = SourceTurnTrace(idx, turn.speaker_key, turn.text, hashlib.sha256(turn.text.encode()).hexdigest(), split_kind=kind)
        for ci, chunk in enumerate(chunks):
            order += 1
            last = ci == len(chunks) - 1
            trace.orders.append(order)
            delivery_by_order[order] = coerce_delivery(turn.delivery)
            # The production compile gate reads ONLY ``speech_rate``.  Give it the pace class the adaptive model
            # actually assumed (never faster than the gate's own rate for that class), so "allocator FEASIBLE"
            # implies "gate PASS" for word languages.  NATURAL stays None = the exact pre-existing default.
            legacy_rate = DELIVERY_MODIFIERS[delivery_by_order[order]].legacy_rate
            gate_rate = None if legacy_rate == SpeechRate.NATURAL else legacy_rate
            try:
                arc_turns.append(
                    DialogueArcTurn(
                        order=order,
                        speaker_key=turn.speaker_key,
                        text=chunk,
                        speech_rate=gate_rate,
                        performance_intent=turn.intent[:240],
                        subtext=turn.emotion[:240],
                        semantic_point_id=turn.semantic_point_id if last else None,
                        utterance_state=turn.utterance_state if last else "COMPLETE",
                        silent_beat_after=turn.silent_beat_after if last else None,
                    )
                )
            except ValueError as exc:  # pragma: no cover - guarded by the splitter
                errors.append(f"DIRECTOR_TURN_INVALID: {order}: {exc}")
        traces.append(trace)

    if len(arc_turns) < 2 and not errors:
        errors.append("DIRECTOR_TOO_FEW_TURNS: a single short line is a plain D1 continuation, not an arc")
    if errors:
        return DirectorCompileResult(False, tuple(errors), None, {}, traces, [])

    # footage schedule = the REAL workflow geometry: first Clip START/CONTINUE, every later Clip CONTINUE 22/22
    first = START_NEW_FOOTAGE_SEC if first_clip_kind == "START" else CONTINUE_NEW_FOOTAGE_SEC
    schedule = [first] + [CONTINUE_NEW_FOOTAGE_SEC] * 64

    plan = build_dialogue_arc_plan(
        continuation_id=continuation_id,
        beat_id=beat_id,
        participants=participants,
        turns=tuple(arc_turns),
        must_complete_points=proposal.must_complete_points,
        optional_points=proposal.optional_points,
        emotional_progression=proposal.emotional_progression,
        relationship_progression=proposal.relationship_progression,
        completion_condition=proposal.completion_condition,
        effective_new_footage_sec=first,
        language=lang,
        duration_model=duration_model,
        footage_schedule=schedule,
        turn_delivery=delivery_by_order,
        camera_movement=camera_movement,
        silent_head_sec=silent_head_sec,
        silent_tail_sec=silent_tail_sec,
        headroom_sec=headroom,
    )
    errors.extend(validate_dialogue_arc_structure(plan))

    timing: list[dict[str, Any]] = []
    for seg in plan.segments:
        footage = schedule[seg.segment_index - 1]
        parts = [(t.text, t.speaker_key, delivery_by_order.get(t.order)) for t in seg.turns]
        a = duration_model.assess_segment(
            parts,
            effective_new_footage_sec=footage,
            language=lang,
            silent_head_sec=silent_head_sec,
            silent_tail_sec=silent_tail_sec,
            has_camera_movement=camera_movement,
            silent=seg.is_silent,
        )
        rec = {"segment_index": seg.segment_index, "new_footage_sec": round(footage, 4), "workflow": first_clip_kind if seg.segment_index == 1 else "CONTINUE_22_22",
               "silent": seg.is_silent, "turn_orders": [t.order for t in seg.turns], **asdict(a)}
        rec["headroom_policy_sec"] = headroom
        rec["flags"] = ["LOW_TIMING_HEADROOM"] if (not seg.is_silent and seg.turns and a.timing_margin_sec + 1e-6 < headroom) else []
        timing.append(rec)
        if a.validation_status != "FEASIBLE" and not seg.is_silent:
            errors.append(f"DIRECTOR_SEGMENT_NOT_FEASIBLE: segment {seg.segment_index} {a.validation_status}")

    # nothing may be lost or duplicated across the whole chain (traceable per source turn)
    for trace in traces:
        frags = [t.text for s in plan.segments for t in s.turns if t.order in trace.orders]
        j = _joiner(trace.source_text)
        if j.join(frags) != trace.source_text:
            errors.append(f"DIRECTOR_SOURCE_TEXT_NOT_PRESERVED: source turn {trace.source_index}")

    warnings: list[str] = []
    for trace, turn in zip(traces, proposal.turns, strict=True):
        if not turn.allow_cross_clip:
            hosts = {s.segment_index for s in plan.segments for t in s.turns if t.order in trace.orders}
            if len(hosts) > 1:
                warnings.append(f"DIRECTOR_CROSS_CLIP_DISALLOWED_BUT_SPLIT: source turn {trace.source_index} spans segments {sorted(hosts)}")

    sidecar = {
        "schema": SIDECAR_SCHEMA,
        "warnings": warnings + [f"LOW_TIMING_HEADROOM: segment {r['segment_index']}" for r in timing if r["flags"]],
        "headroom": {"profile": headroom_profile, "min_headroom_sec": headroom},
        "proposal_sha256": proposal.sha256,
        "arc_source_turns_sha256": plan.source_turns_sha256,
        "language": lang,
        "first_clip_kind": first_clip_kind,
        "timing_model": duration_model.fingerprint,
        "model_diagnostics": {k: v for k, v in duration_model.diagnostics.items() if v},
        "source_turns": [
            {"source_index": t.source_index, "speaker_key": t.speaker_key, "text_sha256": t.source_text_sha256, "orders": t.orders, "split_kind": t.split_kind}
            for t in traces
        ],
        "delivery_by_order": {str(k): v for k, v in delivery_by_order.items()},
        "llm_estimated_clips_needed": proposal.estimated_clips_needed,
        "allocator_segment_count": plan.segment_count,
        "beat_completion_conditions": list(proposal.beat_completion_conditions),
        "per_segment_timing": timing,
        # SPECULATIVE: creative intent for clips beyond this arc.  Never canon, never used as a draft basis.
        "speculative_future": {"status": "SPECULATIVE_NOT_CANON", "intents": list(proposal.speculative_future)},
    }
    return DirectorCompileResult(not errors, tuple(dict.fromkeys(errors)), plan, sidecar, traces, timing)


def attach_director_sidecar(plan_record: Any, sidecar: dict[str, Any]) -> bool:
    """Additive + idempotent: writes allocation_json['creative_director'] once (same column D2 already uses)."""
    allocation = dict(plan_record.allocation_json or {})
    if SIDECAR_KEY in allocation:
        return False
    allocation[SIDECAR_KEY] = sidecar
    plan_record.allocation_json = allocation
    return True


def creative_director_gate_evidence(spec: Any) -> dict[str, Any]:
    """{'creative_director': sidecar} for a spec planned through the opt-in Director path, else {} (adds NO key for
    ordinary planning, so existing Candidate snapshots are unchanged)."""
    sidecar = getattr(spec, "_creative_director_sidecar", None)
    return {"creative_director": sidecar} if isinstance(sidecar, dict) else {}


class DirectorMaterializationError(ValueError):
    pass


def materialize_director_plan(
    session: Any,
    result: DirectorCompileResult,
    *,
    project_id: Any,
    episode_id: Any,
    beat_id: Any,
    dramatic_unit_id: str,
    accepted_clip_count: int,
    beat_max_clip_budget: int,
    existing_expansion_count: int = 0,
) -> Any:
    """The ONE hand-off into the existing durable state machine: ``materialize_dialogue_arc`` (unmodified,
    idempotent by continuation_id) + the additive write-once sidecar.  A rejected compile never reaches the DB."""
    if not result.ok or result.arc_plan is None:
        raise DirectorMaterializationError("DIRECTOR_COMPILE_NOT_OK: " + "; ".join(result.errors))
    from h3_studio.production.dialogue_continuation import materialize_dialogue_arc

    record = materialize_dialogue_arc(
        session, project_id=project_id, episode_id=episode_id, beat_id=beat_id, dramatic_unit_id=dramatic_unit_id,
        arc_plan=result.arc_plan, accepted_clip_count=accepted_clip_count, beat_max_clip_budget=beat_max_clip_budget,
        existing_expansion_count=existing_expansion_count,
    )
    attach_director_sidecar(record, result.sidecar)
    session.flush()
    return record


def lossless_roundtrip(proposal: CreativeDialogueProposal, plan: DialogueArcPlan, traces: Sequence[SourceTurnTrace]) -> bool:
    ok = True
    for trace in traces:
        frags = [t.text for s in plan.segments for t in s.turns if t.order in trace.orders]
        ok &= _joiner(trace.source_text).join(frags) == proposal.turns[trace.source_index - 1].text
    return bool(ok)


__all__ = [
    "CreativeDialogueProposal", "DirectorTurn", "DirectorCompileResult", "SourceTurnTrace", "compile_director_proposal",
    "build_wire_schema", "WIRE_SCHEMA_VERSION", "attach_director_sidecar", "creative_director_gate_evidence", "materialize_director_plan", "DirectorMaterializationError", "split_long_turn", "lossless_roundtrip", "SIDECAR_KEY", "START_NEW_FOOTAGE_SEC", "CONTINUE_NEW_FOOTAGE_SEC",
]
