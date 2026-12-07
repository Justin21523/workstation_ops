"""LF2-R4T-F13: dynamic per-request JSON Schema construction for the planner.

Smoke-tested against the real running llama-server (commit d14ce3d,
2026-09-03): `enum`, `required`, `minItems`/`maxItems` on array `items` all
round-trip correctly, and a property removed from `properties` (with
`additionalProperties: false`, already set on `LLMClipProposal`) cannot be
emitted by the model even when explicitly prompted to include it. No `oneOf`
is needed for this milestone's requirement -- plain property presence and
`required`-list mutation is sufficient and lower-risk.

Only `proposed_realized_event_ids` needs per-request injection: it is the
*only* case where the LLM has a genuine choice to make (the current
scheduled unit legally allows more than one event). When the schedule
allows exactly one event, or none (a BRIDGE unit), the field is removed
from the schema entirely -- the LLM is not asked to fill in something the
backend already knows deterministically (see
`execution_contract.compile_llm_proposal` for the compiler-side half of
this contract, which is the primary correctness guarantee; this schema
constraint is defense-in-depth that also reduces wasted generation/repair
cycles).
"""

from __future__ import annotations

import copy
from typing import Any

from h3_studio.planning.schemas import DialogueMode, DialogueModeDecision, LLMClipProposal

_DIALOGUE_MODE_VALUES: tuple[DialogueMode, ...] = ("NO_DIALOGUE", "ORDINARY_DIALOGUE", "MULTI_TURN_ARC")


def build_dialogue_mode_selector_schema(allowed_modes: tuple[str, ...]) -> dict[str, Any]:
    """LF2-R4T-F14-Q2P Stage A: a tiny classification-only schema -- no
    creative prose, no dialogue lines, no camera/actions. ``allowed_modes``
    is this request's deterministically-narrowed mode set (see
    ``dialogue_mode_envelope.py::_allowed_modes`` -- narrowed only when
    backend authority makes a speaking mode impossible, never from a
    benchmark label or a weak proxy)."""
    schema = copy.deepcopy(DialogueModeDecision.model_json_schema())
    properties = schema.get("properties", {})
    properties["dialogue_mode"] = {"type": "string", "enum": list(allowed_modes)}
    schema["properties"] = properties
    schema["required"] = ["dialogue_mode"]
    return schema


def build_arc_underfill_repair_schema(
    valid_speaker_keys: tuple[str, ...] = (), *, max_dialogue_turns: int | None = None
) -> dict[str, Any]:
    """LF2-R4T-F14-Q2P-R ARC_UNDERFILL_REPAIR: a minimal schema requiring
    only ``dialogue_turns`` and ``dialogue_arc_proposal`` -- the backend
    merges these onto the original Clip's already-valid, unchanged fields
    (purpose/story_intent/style/continuity/camera/actions/audio/ending_state/
    planned_ending_state) rather than asking the model to reproduce them.

    Real-Qwen evidence: the first design reused the full
    ``build_llm_clip_schema(fixed_dialogue_mode="MULTI_TURN_ARC")`` shape,
    which requires the model to both faithfully reproduce every original
    field (up to ~1750 tokens of boilerplate alone) AND write new expanded
    dialogue within one bounded repair call -- 0/25 repairs succeeded across
    two real-Qwen runs, split between outright JSON parse failures and
    quality-gate failures on the reproduced (not the dialogue) fields. This
    schema removes that reproduction burden entirely.

    ``max_dialogue_turns`` (LF2-R4T-F14-Q2P-R2): a real-Qwen forensic run
    found the ONE deterministic cause behind 7/7 repair failures observed --
    ``dialogue_turns`` (documented everywhere else in this contract as "this
    Clip's segment", see ``system_prompts.CLIP_SPEC_SYSTEM_PROMPT`` and
    ``schemas.LLMClipProposal``'s own validator) has no upper bound in this
    schema, so the model filled it with the SAME fully-expanded exchange as
    ``dialogue_arc_proposal.turns``. ``validate_clip_quality`` then checks
    the ENTIRE ``dialogue_turns`` array against this one Clip's speech-timing
    budget (``TIMING_DENSITY``/``DIALOGUE_DURATION_OVER_BUDGET``) -- a
    multi-Clip arc's full text can never fit one Clip's budget, no matter
    how good the dialogue is. Only ``dialogue_arc_proposal.turns`` needs to
    grow; ``dialogue_turns`` must stay bounded by the original Clip's own
    segment size. Passing the caller's already-known ``len(spec.dialogue_turns)``
    here makes that structurally unreachable rather than merely rarer.
    """
    full = copy.deepcopy(LLMClipProposal.model_json_schema())
    defs = full.get("$defs", {})
    dialogue_turns_prop = dict(full["properties"]["dialogue_turns"])
    dialogue_turns_prop["minItems"] = 1
    if max_dialogue_turns is not None:
        dialogue_turns_prop["maxItems"] = max(1, max_dialogue_turns)
    if valid_speaker_keys:
        speaker_enum = list(dict.fromkeys(str(key) for key in valid_speaker_keys))
        for def_name in ("LLMDialogueTurn", "DialogueArcTurn"):
            speaker_prop = defs.get(def_name, {}).get("properties", {}).get("speaker_key")
            if isinstance(speaker_prop, dict):
                speaker_prop["enum"] = speaker_enum
        participants_items = (
            defs.get("LLMDialogueArcProposal", {}).get("properties", {}).get("participants", {}).get("items")
        )
        if isinstance(participants_items, dict):
            participants_items["enum"] = speaker_enum
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "dialogue_turns": dialogue_turns_prop,
            "dialogue_arc_proposal": {"$ref": "#/$defs/LLMDialogueArcProposal"},
        },
        "required": ["dialogue_turns", "dialogue_arc_proposal"],
        "$defs": defs,
    }


def build_llm_clip_schema(
    allowed_event_ids: tuple[str, ...],
    valid_speaker_keys: tuple[str, ...] = (),
    fixed_dialogue_mode: DialogueMode | None = None,
    authored_line_ids: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Return a fresh ``LLMClipProposal`` JSON schema constrained to the
    current scheduled unit's real event choice, if any.

    ``allowed_event_ids`` is the exact
    ``beat_execution_plan["allowed_event_ids_this_clip"]`` set for this
    ordinal. Only when it has more than one entry does the model get asked
    to choose -- otherwise ``proposed_realized_event_ids`` is removed from
    the schema entirely, so the model cannot author it at all.

    ``valid_speaker_keys`` is this request's exact backend-authorized speaker
    identity set (never a fixed cast). When non-empty, every ``speaker_key``
    location (``LLMDialogueTurn``, ``DialogueArcTurn``) and
    ``LLMDialogueArcProposal.participants`` item is constrained to that
    request-scoped enum, so the model cannot invent or misname a speaker.
    When empty (no backend speaker authority resolved for this request),
    those locations stay unconstrained strings -- the existing backend
    reference/speaker-authority gate (``execution_contract.py``) remains the
    real fail-closed check regardless of whether a schema-level enum could be
    built.

    ``authored_line_ids`` is this request's exact set of backend-authored
    ``DialogueLine.line_key`` values available this Clip (LF2-R4T-F14-Q2P-R).
    ``LLMDialogueTurn.line_id`` stays optional/nullable (a Clip may have no
    authored obligation, or a turn may not correspond to one), but when
    non-empty it can now only ever be null or one of these exact backend
    values -- root-causing the real-Qwen ``DIALOGUE_LINE_AUTHORITY_UNRESOLVED``
    failure, where the model previously had no way to know the correct value
    of a completely unconstrained, unexplained field and occasionally
    hallucinated one that could never resolve (see
    ``execution_contract.compile_llm_proposal``, which still fails closed on
    anything outside this set -- this schema constraint makes that outcome
    structurally unreachable rather than merely rarer).
    """
    schema = copy.deepcopy(LLMClipProposal.model_json_schema())
    properties = schema.get("properties", {})
    required = list(schema.get("required", []))
    # Q2: optional dialogue_turns let a real model bury intended spoken text
    # in descriptive audio/actions prose, bypassing the timing/D1 contract.
    # Requiring the array is structural only: silent clips explicitly return
    # [], while every spoken line must be represented as typed dialogue data.
    if "dialogue_turns" not in required:
        required.append("dialogue_turns")
    # Q2: dialogue_mode must be a REQUIRED, non-null enum in the schema a real
    # model actually receives. The Pydantic field stays `DialogueMode | None`
    # (see schemas.py) purely to let legacy stored payloads that never had
    # this key validate; the live request schema here must not offer the
    # model a null escape hatch, and an explicit null in a live response is
    # therefore rejected by LLMClipProposal's own validator rather than
    # silently treated as legacy data.
    properties["dialogue_mode"] = {
        "type": "string",
        # LF2-R4T-F14-Q2P: when fixed_dialogue_mode is given (Stage B of the
        # two-stage planner, called only after Stage A has already chosen a
        # mode), the schema offers exactly ONE enum value -- the model
        # cannot contradict Stage A's decision by construction, rather than
        # being asked politely not to. Free-choice single-stage calls keep
        # all three values, unchanged from Q2.
        "enum": [fixed_dialogue_mode] if fixed_dialogue_mode else list(_DIALOGUE_MODE_VALUES),
        "description": properties.get("dialogue_mode", {}).get("description", ""),
    }
    if "dialogue_mode" not in required:
        required.append("dialogue_mode")
    if fixed_dialogue_mode == "NO_DIALOGUE":
        # Structurally [] , not just required: maxItems 0 plus the required
        # array key together mean the model must emit dialogue_turns: [].
        properties["dialogue_turns"]["maxItems"] = 0
        properties.pop("dialogue_arc_proposal", None)
    elif fixed_dialogue_mode == "ORDINARY_DIALOGUE":
        properties.pop("dialogue_arc_proposal", None)
    elif fixed_dialogue_mode == "MULTI_TURN_ARC":
        properties["dialogue_turns"]["minItems"] = 1
        # Drop the anyOf-with-null branch so a required key cannot legally
        # be satisfied with `null` -- mirrors the same non-null-enum
        # tightening already applied to dialogue_mode above. A bare $ref
        # (no sibling keys), matching the existing plain-$ref pattern
        # already used elsewhere in this schema (e.g. dialogue_turns items).
        properties["dialogue_arc_proposal"] = {"$ref": "#/$defs/LLMDialogueArcProposal"}
        if "dialogue_arc_proposal" not in required:
            required.append("dialogue_arc_proposal")
    if valid_speaker_keys:
        speaker_enum = list(dict.fromkeys(str(key) for key in valid_speaker_keys))
        defs = schema.get("$defs", {})
        for def_name in ("LLMDialogueTurn", "DialogueArcTurn"):
            speaker_prop = defs.get(def_name, {}).get("properties", {}).get("speaker_key")
            if isinstance(speaker_prop, dict):
                speaker_prop["enum"] = speaker_enum
        participants_items = (
            defs.get("LLMDialogueArcProposal", {}).get("properties", {}).get("participants", {}).get("items")
        )
        if isinstance(participants_items, dict):
            participants_items["enum"] = speaker_enum
    if authored_line_ids:
        line_id_enum = list(dict.fromkeys(str(item) for item in authored_line_ids))
        defs = schema.get("$defs", {})
        line_id_prop = defs.get("LLMDialogueTurn", {}).get("properties", {}).get("line_id")
        if isinstance(line_id_prop, dict):
            defs["LLMDialogueTurn"]["properties"]["line_id"] = {
                "anyOf": [{"type": "string", "enum": line_id_enum}, {"type": "null"}],
                "default": None,
                "title": line_id_prop.get("title", "Line Id"),
            }
    if len(allowed_event_ids) > 1:
        properties["proposed_realized_event_ids"] = {
            "type": "array",
            "items": {"type": "string", "enum": list(allowed_event_ids)},
            "minItems": 1,
            "maxItems": len(allowed_event_ids),
        }
        if "proposed_realized_event_ids" not in required:
            required.append("proposed_realized_event_ids")
    else:
        properties.pop("proposed_realized_event_ids", None)
        required = [item for item in required if item != "proposed_realized_event_ids"]
    # beat_event_ids/beat_events_advanced are legacy/back-compat fields the
    # compiler now ignores whenever a real BeatExecutionSchedule is present
    # (see compile_llm_proposal) -- never require them, but leave them
    # present so older evidence-replay tooling and any caller that skips the
    # schedule (schedule_known=False) keep working unchanged.
    #
    # LF2-R4T-F14-F sec.5/26-30: removing these two fields from `properties`
    # was evaluated as the batch's single highest-confidence optimization
    # candidate and passed a 12-case diagnostic A/B (6.01-15.01% Stage-B
    # completion-token reduction, zero quality regression), but FAILED the
    # final frozen 32-case matched A/B's latency-promotion gate: p50 latency
    # regressed 9.21%, p90 improved only 1.43%, avg-LLM-calls improved only
    # 1.77% -- none clearing the required >=15%/>=15%/>=20% thresholds (see
    # docs/production_runs/lf2_r4t_f14f_final32_ab.json and
    # docs/LF2-R4T-F14-F-ACCEPTANCE-REPORT.md). Per the ticket's explicit
    # rule, an optimization that does not survive the final gate is reverted
    # rather than committed -- this schema intentionally still emits both
    # fields, matching pre-F14-F (`b88d8c1`) behavior exactly.
    schema["properties"] = properties
    schema["required"] = required
    return schema
