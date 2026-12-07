"""LF2-R4T-F14-G: deterministic H3 prompt semantic coverage auditor.

Existing golden/invariant/closure tests
(``test_lf2_r4t_f12_golden_prompts.py``, ``test_lf2_r4t_f12_prompt_invariants.py``,
``test_lf2_r4t_prompt_closure_r2.py``) prove STRUCTURAL parity -- no leaked
``<d>``/``<Audio N>`` tags, no duplicate dialogue, correct Subject
enumeration. They never prove SEMANTIC COMPLETENESS: that every real,
currently-authorized creative/authority obligation on a Clip actually
reaches the correct one of H3's six official sections
(``subject_definitions``/``summary``/``retention_analysis``/
``detailed_description``/``overall_soundscape``/``non_diegetic_music``).
This module is that separate, additive auditor.

No second LLM judge, no embedding similarity, no fuzzy semantic matching.
Every row is derived from typed source objects (``ClipSpec``,
``H3ExecutionPromptResult.sections``, resolved authority dicts already built
elsewhere) via exact/structural checks. The auditor is READ-ONLY: it never
mutates a prompt, a section, a binding, or a reference -- it only reports.

The live H3 prompt compiler (``h3_execution_prompt.py::project_h3_execution_prompt``)
has no typed per-section IR (confirmed by exhaustive grep across the
repository for anything named ``H3PromptIR``/``PromptSection``/
``SixSectionPrompt`` -- zero hits); ``H3ExecutionPromptResult.sections``
(a ``dict[str, str]`` of raw section text) is the closest existing
structure, and is the real compiler trace this auditor verifies against.
Substring/structural checks against that dict are the correct verification
level here, not a workaround for a missing IR that does not exist.

Requirement-level rule (binding correction from the F14-G plan review):
a nullable Pydantic field means the SOURCE may legitimately be absent
(-> NOT_APPLICABLE). It does NOT mean a POPULATED, accepted creative-
authority field may be silently discarded by the compiler and still called
covered. Requirement level is:
  - SOURCE ABSENT -> NOT_APPLICABLE (or OPTIONAL when architecture makes the
    obligation itself optional even when populated, e.g. ambience/foley).
  - SOURCE PRESENT and the field is accepted creative/canonical/reference
    production authority -> REQUIRED-WHEN-AUTHORED, unless the repository
    architecture explicitly classifies it advisory-only (documented per-row
    below, with the evidence for that classification named in ``detail``).
HUMAN_ADVISORY is reserved for obligations that are inherently subjective
after projection (e.g. whether prose artistically conveys a nuance) -- never
used merely because "the compiler currently ignores this field." A
compiler omission with no approved projection is reported as
``REQUIRED_AUTHORITATIVE_SEMANTIC_WITH_NO_APPROVED_PROJECTION``, not quietly
reclassified to dodge a would-be failure.

LF2-R4T-F14-G-R additions (binding corrections from the G-R plan review):
- ``spec.purpose``/``spec.story_intent`` are now render-facing authority --
  ``SCHEDULED_DRAMATIC_OBJECTIVE`` verifies their exact text reached
  ``detailed_description``, not merely that a pre-compile quality-gate
  stage passed. This also closes ``DialogueArcSegmentPlan.micro_objective``.
- A durable DialogueArc segment (segment 2+, no fresh full creative
  generation call) is architecturally DIFFERENT from a standalone Clip's
  top-level narrative-annotation fields: ``segment.subtext`` and
  ``segment.relationship_delta_target`` ARE render-facing performance
  direction for that segment and must reach ``detailed_description``
  (via the merged actions/performance channel) -- this does NOT change the
  top-level, standalone ``NARRATIVE_ANNOTATION.*`` classification, which
  remains OPTIONAL/advisory-only on its own separate, documented basis.
- The general blocking predicate (``H3PromptSemanticCoverageReport.blocking_rows``):
  a `NOT_DETERMINISTICALLY_VERIFIABLE` result on a "hard" obligation (speaker
  identity, voice/reference binding, physical mouth, canonical source, exact
  dialogue, listener/handoff) is NEVER an acceptable final state -- it
  blocks exactly like `MISSING`. Only genuinely non-hard, schema-limited
  semantics (e.g. an environmental/non-character vocal event's owner) may
  remain non-verifiable without blocking.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from h3_studio.planning.h3_execution_prompt import (
    _V2_AUTHORIZED_TRANSITION_LEAK_RE,
    H3_OFFICIAL_NATIVE_REF2VA_V2,
    H3ExecutionPromptResult,
    _clean_model_facing_text,
    _previous_ending_whitelist_text,
    _silent_previous_ending_text,
    _v2_soundscape_line,
    build_h3_speaker_token_map,
)
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.director import (
    _V2_DEFAULT_COVERAGE_STRATEGY,
    _V2_GENERIC_SHOT_PURPOSES,
)
from h3_studio.production.speech_delivery import delivery_intent_prose, speech_rate_prose

COVERAGE_SCHEMA_VERSION = 2


class RequirementLevel(StrEnum):
    REQUIRED = "REQUIRED"
    OPTIONAL = "OPTIONAL"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class VerificationStatus(StrEnum):
    VERIFIED_DETERMINISTIC = "VERIFIED_DETERMINISTIC"
    MISSING = "MISSING"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    HUMAN_ADVISORY = "HUMAN_ADVISORY"
    NOT_DETERMINISTICALLY_VERIFIABLE = "NOT_DETERMINISTICALLY_VERIFIABLE"
    # A populated, accepted creative-authority field with no approved
    # destination in the current H3 grammar -- never silently marked
    # covered, never silently marked a routine "advisory" gap either.
    REQUIRED_AUTHORITATIVE_SEMANTIC_WITH_NO_APPROVED_PROJECTION = (
        "REQUIRED_AUTHORITATIVE_SEMANTIC_WITH_NO_APPROVED_PROJECTION"
    )


class VerificationMethod(StrEnum):
    STRUCTURAL_COMPILER_TRACE = "STRUCTURAL_COMPILER_TRACE"
    EXACT_TEXT = "EXACT_TEXT"
    EXACT_BINDING = "EXACT_BINDING"
    EXACT_REFERENCE_IDENTITY = "EXACT_REFERENCE_IDENTITY"
    SECTION_PRESENCE = "SECTION_PRESENCE"
    PRE_COMPILE_QUALITY_GATE_AUTHORING_VALIDATION = "PRE_COMPILE_QUALITY_GATE_AUTHORING_VALIDATION"
    HUMAN_ADVISORY = "HUMAN_ADVISORY"


class CoverageStage(StrEnum):
    """Lifecycle stage at which semantic coverage was evaluated.

    PRE_BIND is diagnostic adapter evidence. FINAL_SUBMISSION is evaluated
    after late-bound canonical ending, reference, and voice authority are
    available and is the only stage allowed to gate a real submission.
    """

    PRE_BIND = "PRE_BIND_COVERAGE"
    FINAL_SUBMISSION = "FINAL_SUBMISSION_COVERAGE"


_H3_SECTIONS = (
    "subject_definitions", "summary", "retention_analysis",
    "detailed_description", "overall_soundscape", "non_diegetic_music",
)

# LF2-R4T-F14-G-R sec.13/14: obligation keys where a hard production
# invariant is at stake (identity, binding, canonical source, exact
# dialogue). For these, NOT_DETERMINISTICALLY_VERIFIABLE is NEVER an
# acceptable final state -- real authority must be supplied, or it blocks
# exactly like MISSING. Non-hard, genuinely schema-limited obligations
# (e.g. an unbindable environmental vocal event) are intentionally excluded.
HARD_OBLIGATION_KEYS = frozenset({
    "PRESENT_SUBJECTS", "CANONICAL_ENTRY_STATE", "SCHEDULED_DRAMATIC_OBJECTIVE",
    "ACTIONS_PERFORMANCE", "CAMERA_FRAMING", "DIALOGUE_EXACT_SEGMENT", "DIALOGUE_ORDER",
    "SPEAKER_DIALOGUE_ASSOCIATION", "SPEAKER_VOICE_MOUTH_IDENTITY", "LISTENER_MOUTH_BEHAVIOR",
    "SPEAKER_HANDOFF_SEMANTIC", "NO_DIALOGUE_SILENCE_CONTRACT", "INTENTIONAL_VOCAL_EVENTS",
    "INTENTIONAL_VOCAL_EVENT_OWNER_BINDING", "ENVIRONMENT_TEMPORAL_AUTHORITY",
    "CONTINUITY_ENDING_STATE", "CONTINUITY_AUTHORED_INSTRUCTION", "EXPECTED_ENDING_HANDOFF",
    "AMBIENCE_FOLEY", "REFERENCE_VOICE_ROLES", "DIALOGUE_TURN_DELIVERY",
    "DIRECTOR_SCENE_PLAN", "DIRECTOR_SHOT_PURPOSE", "DIRECTOR_SHOT_INTENT", "DIRECTOR_SPATIAL_BLOCKING",
    "DIRECTOR_TRANSITION_INTENT", "DIALOGUE_PERFORMANCE_DIRECTION",
    "DIALOGUE_INTERRUPTION_SEMANTICS", "PREVIOUS_APPROVED_ENDING",
    "ARC_SEGMENT.micro_objective", "ARC_SEGMENT.listener_behavior", "ARC_SEGMENT.performance_intent",
    "ARC_SEGMENT.subtext", "ARC_SEGMENT.relationship_delta_target", "ARC_SEGMENT.camera_intent",
    "ARC_SEGMENT.expected_handoff",
})


class SemanticCoverageRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    obligation_key: str
    requirement: RequirementLevel
    status: VerificationStatus
    verification_method: VerificationMethod
    destination_section: str | None = None
    source_path: str | None = None
    source_sha256: str | None = None
    detail: str = Field(min_length=1)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _row(
    key: str, requirement: RequirementLevel, status: VerificationStatus,
    method: VerificationMethod, *, destination: str | None = None,
    source_path: str | None = None, source_value: str | None = None, detail: str,
) -> SemanticCoverageRow:
    return SemanticCoverageRow(
        obligation_key=key, requirement=requirement, status=status, verification_method=method,
        destination_section=destination, source_path=source_path,
        source_sha256=_sha256(source_value) if source_value else None, detail=detail,
    )


class H3PromptSemanticCoverageReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    coverage_schema_version: int = COVERAGE_SCHEMA_VERSION
    coverage_stage: CoverageStage = CoverageStage.PRE_BIND
    clip_id: str | None = None
    candidate_id: str | None = None
    execution_prompt_sha256: str
    source_spec_semantic_sha256: str | None = None
    speaker_voice_authority_sha256: str | None = None
    reference_authority_sha256: str | None = None
    rows: tuple[SemanticCoverageRow, ...]

    @property
    def blocking_rows(self) -> tuple[SemanticCoverageRow, ...]:
        """LF2-R4T-F14-G-R sec.13: the one authoritative blocking predicate.
        Anything other than an allowed deterministic PASS state on a
        REQUIRED obligation blocks -- MISSING,
        REQUIRED_AUTHORITATIVE_SEMANTIC_WITH_NO_APPROVED_PROJECTION, and
        (for HARD_OBLIGATION_KEYS only) NOT_DETERMINISTICALLY_VERIFIABLE. A
        status added later that is not VERIFIED_DETERMINISTIC/NOT_APPLICABLE
        blocks by construction -- it can never silently become non-blocking.
        OPTIONAL rows never block regardless of status.
        """
        allowed = {VerificationStatus.VERIFIED_DETERMINISTIC, VerificationStatus.NOT_APPLICABLE}
        blocking: list[SemanticCoverageRow] = []
        for row in self.rows:
            if row.requirement != RequirementLevel.REQUIRED:
                continue
            if row.status in allowed:
                continue
            if row.status == VerificationStatus.NOT_DETERMINISTICALLY_VERIFIABLE and row.obligation_key not in HARD_OBLIGATION_KEYS:
                continue
            blocking.append(row)
        return tuple(blocking)

    @property
    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in self.rows:
            counts[f"requirement.{row.requirement.value}"] = counts.get(f"requirement.{row.requirement.value}", 0) + 1
            counts[f"status.{row.status.value}"] = counts.get(f"status.{row.status.value}", 0) + 1
        return counts

    @property
    def required_missing_rows(self) -> tuple[SemanticCoverageRow, ...]:
        return tuple(
            row for row in self.rows
            if row.requirement == RequirementLevel.REQUIRED and row.status == VerificationStatus.MISSING
        )

    @property
    def open_required_gap_rows(self) -> tuple[SemanticCoverageRow, ...]:
        return tuple(
            row for row in self.rows
            if row.status == VerificationStatus.REQUIRED_AUTHORITATIVE_SEMANTIC_WITH_NO_APPROVED_PROJECTION
        )

    @property
    def human_advisory_rows(self) -> tuple[SemanticCoverageRow, ...]:
        return tuple(row for row in self.rows if row.status == VerificationStatus.HUMAN_ADVISORY)

    @property
    def deterministic_required_coverage_rate(self) -> float | None:
        deterministically_verifiable_required = [
            row for row in self.rows
            if row.requirement == RequirementLevel.REQUIRED
            and row.status != VerificationStatus.NOT_DETERMINISTICALLY_VERIFIABLE
        ]
        if not deterministically_verifiable_required:
            return None
        verified = sum(
            1 for row in deterministically_verifiable_required
            if row.status == VerificationStatus.VERIFIED_DETERMINISTIC
        )
        return round(verified / len(deterministically_verifiable_required), 4)

    def semantic_dump(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    @property
    def coverage_semantic_sha256(self) -> str:
        return _sha256(json.dumps(self.semantic_dump(), sort_keys=True))


def _present_bindings(spec: ClipSpec) -> list[Any]:
    present = set(spec.present_subject_keys)
    bindings = spec.bindings if not present else tuple(b for b in spec.bindings if b.speaker_key in present)
    return sorted(bindings, key=lambda item: item.subject_index)


def evaluate_h3_prompt_semantic_coverage(
    spec: ClipSpec,
    execution_result: H3ExecutionPromptResult,
    *,
    clip_id: str | None = None,
    candidate_id: str | None = None,
    workflow_role: str | None = None,
    environment_authority: Mapping[str, Any] | None = None,
    previous_canonical_authority: Mapping[str, Any] | None = None,
    actual_ending_authority: Mapping[str, Any] | None = None,
    quality_gate_report: Mapping[str, Any] | None = None,
    speaker_voice_authority: Mapping[str, Any] | None = None,
    reference_authority: Mapping[str, Any] | None = None,
    coverage_stage: CoverageStage = CoverageStage.PRE_BIND,
) -> H3PromptSemanticCoverageReport:
    """Pure, deterministic core evaluator.

    Callers that have a DB session resolve ``previous_canonical_authority``/
    ``actual_ending_authority`` via the EXISTING authority functions
    (``domain.invariants.resolve_continuation_source``,
    ``StoryPacket.previous_actual_ending_state`` /
    ``candidate_adapter.py``'s ``actual_ending_authority`` block) and pass
    the already-resolved dict here -- this function never re-derives
    canonical/ownership authority itself, only verifies it reached the
    prompt.
    """

    sections = dict(execution_result.sections)
    rows: list[SemanticCoverageRow] = []
    present = _present_bindings(spec)
    active_speakers = set(execution_result.active_speakers)
    role = (workflow_role or "START").upper()
    detailed = sections.get("detailed_description", "")
    soundscape = sections.get("overall_soundscape", "")

    # -- PRESENT_SUBJECTS ---------------------------------------------------
    missing_subjects = [
        b for b in present
        if f"<Subject {b.subject_index}>" not in sections.get("subject_definitions", "")
    ]
    rows.append(_row(
        "PRESENT_SUBJECTS", RequirementLevel.REQUIRED,
        VerificationStatus.MISSING if missing_subjects else VerificationStatus.VERIFIED_DETERMINISTIC,
        VerificationMethod.STRUCTURAL_COMPILER_TRACE, destination="subject_definitions",
        source_path="spec.present_subject_keys",
        detail=(
            f"missing subject tags for: {[b.speaker_key for b in missing_subjects]}" if missing_subjects
            else f"all {len(present)} present binding(s) have a <Subject N> tag in subject_definitions."
        ),
    ))

    # -- CANONICAL_ENTRY_STATE (this Clip's continuity source, N-1 CONTINUE) --
    if role != "CONTINUE":
        rows.append(_row(
            "CANONICAL_ENTRY_STATE", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
            VerificationMethod.SECTION_PRESENCE,
            detail="workflow_role is not CONTINUE (a START Clip has no previous canonical entry state).",
        ))
    else:
        source = str((actual_ending_authority or {}).get("source") or "")
        rows.append(_row(
            "CANONICAL_ENTRY_STATE", RequirementLevel.REQUIRED,
            VerificationStatus.VERIFIED_DETERMINISTIC if source == "APPROVED_CANONICAL" else VerificationStatus.MISSING,
            VerificationMethod.STRUCTURAL_COMPILER_TRACE, destination="detailed_description",
            source_path="actual_ending_authority.source",
            detail=(
                f"actual_ending_authority.source={source!r} -- must be 'APPROVED_CANONICAL' for a CONTINUE "
                "Clip (candidate_adapter.py tags 'START' only when no accepted predecessor exists; a "
                "rejected sibling Candidate's ending state is never written to Clip.actual_ending_state_json "
                "at all -- see domain/invariants.py::resolve_continuation_source, candidate_approval.py:421)."
            ),
        ))
        # LF2-R4T-F15-G: h3_execution_prompt.py now projects the previous
        # approved ending through a POSITIVE WHITELIST (SPEECH) or denylist
        # (SILENT) -- it deliberately no longer dumps every raw dict value
        # verbatim (story_state.purpose/internal IDs/hashes must NOT reach
        # the model). Checking every raw value of actual_ending_authority.state
        # against detailed_description would therefore always flag the
        # correctly-excluded fields as "missing." Coverage must verify the
        # RESOLVED projection survived compilation, not every discarded raw
        # field (repair brief section 21) -- so this now replays the exact
        # same projection function project_h3_execution_prompt() used.
        ending_state = actual_ending_authority.get("state") if actual_ending_authority else None
        is_silent_mode = not spec.dialogue_turns and not spec.intentional_vocal_events
        resolved_ending_text = (
            _silent_previous_ending_text(ending_state)
            if is_silent_mode
            else _previous_ending_whitelist_text(ending_state)
        )
        ending_represented = bool(ending_state) and resolved_ending_text in detailed
        rows.append(_row(
            "PREVIOUS_APPROVED_ENDING", RequirementLevel.REQUIRED,
            VerificationStatus.VERIFIED_DETERMINISTIC
            if source == "APPROVED_CANONICAL" and ending_represented
            else VerificationStatus.MISSING,
            VerificationMethod.STRUCTURAL_COMPILER_TRACE, destination="detailed_description",
            source_path="actual_ending_authority.state",
            detail=(
                "previous approved ending state is represented in the executable authority text."
                if source == "APPROVED_CANONICAL" and ending_represented
                else "previous approved ending state is missing or not represented in the executable prompt."
            ),
        ))

    # -- SCHEDULED_DRAMATIC_OBJECTIVE ----------------------------------------
    # LF2-R4T-F14-G-R: architecture decision -- purpose/story_intent ARE
    # render-facing dramatic-direction authority and must reach the live H3
    # prompt (h3_execution_prompt.py::_dramatic_objective_line). Verified by
    # exact-text presence in detailed_description, not merely by the
    # pre-compile CLIP_PURPOSE quality-gate stage (that gate alone can only
    # prove "purpose exists / is valid," never that H3 received it). This
    # also closes DialogueArc.micro_objective, which maps into these fields.
    objective_missing = [
        field for field, value in (("purpose", spec.purpose), ("story_intent", spec.story_intent))
        if value not in detailed
    ]
    rows.append(_row(
        "SCHEDULED_DRAMATIC_OBJECTIVE", RequirementLevel.REQUIRED,
        VerificationStatus.MISSING if objective_missing else VerificationStatus.VERIFIED_DETERMINISTIC,
        VerificationMethod.EXACT_TEXT, destination="detailed_description",
        source_path="spec.purpose / spec.story_intent",
        detail=(
            f"field(s) not found verbatim in detailed_description: {objective_missing}" if objective_missing
            else "spec.purpose and spec.story_intent both appear verbatim in detailed_description "
            "(the dramatic-objective line)."
        ),
    ))

    # -- ACTIONS_PERFORMANCE --------------------------------------------------
    rows.append(_row(
        "ACTIONS_PERFORMANCE", RequirementLevel.REQUIRED,
        VerificationStatus.VERIFIED_DETERMINISTIC if spec.actions and spec.actions in detailed else VerificationStatus.MISSING,
        VerificationMethod.EXACT_TEXT, destination="detailed_description", source_path="spec.actions",
        source_value=spec.actions,
        detail="spec.actions must appear verbatim in detailed_description (both SILENT and SPEECH branches interpolate it directly).",
    ))

    # -- CAMERA_FRAMING ---------------------------------------------------
    # LF2-R4T-F15-G: h3_execution_prompt.py now resolves ONE camera
    # authority per Clip -- director_prose(spec.shot_intent, ...) when
    # ShotIntent/SceneDirectorPlan data exists, spec.camera only as the
    # fallback for Clips with no director data. Requiring spec.camera
    # verbatim unconditionally would fail every Clip where the resolved
    # authority is director_prose instead -- coverage must verify the
    # RESOLVED semantics survived, not every discarded raw/advisory
    # duplicate (repair brief section 21).
    director_camera_text = ""
    if spec.shot_intent is not None:
        from h3_studio.production.director import director_prose

        director_camera_text = director_prose(
            spec.shot_intent, blocking=spec.spatial_blocking, scene_plan=spec.scene_director_plan
        )
    camera_authority_present = bool(spec.camera and spec.camera in detailed) or bool(
        director_camera_text and director_camera_text in detailed
    )
    rows.append(_row(
        "CAMERA_FRAMING", RequirementLevel.REQUIRED,
        VerificationStatus.VERIFIED_DETERMINISTIC if camera_authority_present else VerificationStatus.MISSING,
        VerificationMethod.EXACT_TEXT, destination="detailed_description",
        source_path="spec.camera OR director_prose(spec.shot_intent, ...)",
        source_value=spec.camera,
        detail=(
            "the resolved camera authority (spec.camera when no ShotIntent is authored, "
            "else director_prose output) must appear verbatim in detailed_description."
        ),
    ))

    # -- DIRECTOR / CAMERA / BLOCKING --------------------------------------
    scene_plan = spec.scene_director_plan
    if scene_plan is None:
        rows.append(_row(
            "DIRECTOR_SCENE_PLAN", RequirementLevel.NOT_APPLICABLE,
            VerificationStatus.NOT_APPLICABLE, VerificationMethod.SECTION_PRESENCE,
            detail="no SceneDirectorPlan authored on this Clip.",
        ))
    else:
        # B2-R2B: compare against the SAME model-facing text the renderer
        # actually emits, not the raw authored value. director_prose()/
        # director_prose_v2() route every SceneDirectorPlan subfield through
        # _clean_model_facing_text() (h3_execution_prompt.py) before it ever
        # reaches detailed_description -- e.g. a raw value containing a
        # literal Beat/event identity token ("event-1") is deliberately,
        # correctly stripped there. Cleaning here too (the exact same
        # canonical helper, not a second divergent regex) closes that
        # renderer-vs-checker parity gap without weakening genuine-omission
        # detection: a value that cleans to nothing meaningful, or whose
        # cleaned text still never reaches detailed_description, still
        # reports MISSING below.
        plan_values = [
            _clean_model_facing_text(scene_plan.visual_objective),
            _clean_model_facing_text(scene_plan.coverage_strategy),
            _clean_model_facing_text(scene_plan.shot_rhythm),
            _clean_model_facing_text(scene_plan.camera_style),
            _clean_model_facing_text(scene_plan.reaction_coverage),
            _clean_model_facing_text(scene_plan.spatial_continuity_guidance),
            _clean_model_facing_text(scene_plan.environment_lighting_continuity),
            _clean_model_facing_text(scene_plan.transition_language),
            _clean_model_facing_text(scene_plan.axis_guidance),
        ]
        if execution_result.prompt_profile == H3_OFFICIAL_NATIVE_REF2VA_V2:
            # V2 content policy deliberately drops this one specific
            # backend-authority default phrase ("Preserve the authorized
            # transition into and out of this Clip.") from the model-facing
            # prompt -- see _V2_AUTHORIZED_TRANSITION_LEAK_RE. A real,
            # non-default authored transition_language value is still
            # required verbatim like every other field.
            plan_values = [
                value
                for value in plan_values
                if not _V2_AUTHORIZED_TRANSITION_LEAK_RE.fullmatch(f" {value}")
            ]
            # B2-R2B: director_prose_v2() excludes SceneDirectorPlan.
            # coverage_strategy's near-duplicate default ("Keep the current
            # story action readable in one deliberate composition.")
            # UNCONDITIONALLY whenever it is still exactly that unmodified
            # default -- not only when ShotIntent.subjects_framed happens to
            # be populated (production/director.py's own docstring records
            # this: "a real fixture with empty subjects_framed still
            # exhibited this exact duplication"). The previous
            # `shot.subjects_framed`-gated exemption here was stale relative
            # to that renderer behavior and is removed.
            if scene_plan.coverage_strategy.strip() == _V2_DEFAULT_COVERAGE_STRATEGY:
                plan_values = [
                    value
                    for value in plan_values
                    if value != _clean_model_facing_text(scene_plan.coverage_strategy)
                ]
        missing_plan = [value for value in plan_values if value and value not in detailed]
        rows.append(_row(
            "DIRECTOR_SCENE_PLAN", RequirementLevel.REQUIRED,
            VerificationStatus.MISSING if missing_plan else VerificationStatus.VERIFIED_DETERMINISTIC,
            VerificationMethod.EXACT_TEXT, destination="detailed_description",
            source_path="spec.scene_director_plan",
            detail=(
                "SceneDirectorPlan field(s) missing from detailed_description."
                if missing_plan else "all authored SceneDirectorPlan prose reaches detailed_description."
            ),
        ))

    shot = spec.shot_intent
    if shot is None:
        rows.append(_row(
            "DIRECTOR_SHOT_INTENT", RequirementLevel.NOT_APPLICABLE,
            VerificationStatus.NOT_APPLICABLE, VerificationMethod.SECTION_PRESENCE,
            detail="no ShotIntent authored on this Clip.",
        ))
    else:
        shot_purpose_phrase = shot.shot_purpose.replace("_", " ").lower()
        # V2 content policy: a generic shot_purpose (COVERAGE/HOLD/
        # TRANSITION) adds no information beyond the framing text itself,
        # so director_prose_v2 deliberately never serializes it as a bare
        # orphan word (the confirmed "coverage." fragment bug) -- its
        # absence for exactly these three values is intentional, not
        # missing coverage.
        v2_generic_purpose_intentionally_absent = (
            execution_result.prompt_profile == H3_OFFICIAL_NATIVE_REF2VA_V2
            and shot.shot_purpose in _V2_GENERIC_SHOT_PURPOSES
        )
        purpose_present = shot_purpose_phrase in detailed or v2_generic_purpose_intentionally_absent
        rows.append(_row(
            "DIRECTOR_SHOT_PURPOSE", RequirementLevel.REQUIRED,
            VerificationStatus.VERIFIED_DETERMINISTIC
            if purpose_present else VerificationStatus.MISSING,
            VerificationMethod.EXACT_TEXT, destination="detailed_description",
            source_path="spec.shot_intent.shot_purpose",
            detail=("shot purpose reaches the live prompt."
                    if shot_purpose_phrase in detailed
                    else "V2 policy intentionally omits this generic shot purpose."
                    if v2_generic_purpose_intentionally_absent
                    else "shot purpose is missing from the live prompt."),
        ))
        required_shot_values = [shot.start_framing, shot.end_framing, shot.movement_target]
        if shot.camera_movement == "STATIC":
            required_shot_values = [shot.start_framing, shot.end_framing]
        missing_shot = [value for value in required_shot_values if value and value not in detailed]
        rows.append(_row(
            "DIRECTOR_SHOT_INTENT", RequirementLevel.REQUIRED,
            VerificationStatus.MISSING if missing_shot else VerificationStatus.VERIFIED_DETERMINISTIC,
            VerificationMethod.EXACT_TEXT, destination="detailed_description",
            source_path="spec.shot_intent.start_framing / movement / end_framing",
            detail=(
                "ShotIntent start/movement/end semantics are missing from detailed_description."
                if missing_shot else "ShotIntent start/movement/end semantics reach the live prompt."
            ),
        ))
        transition_phrases = {
            "CONTINUOUS": ("continuous through both boundaries", "continuous continuation"),
            "CUT": ("authorized deliberate cut", "authorized cut", "a deliberate cut"),
            "REACTION_CUT": ("authorized deliberate reaction cut", "authorized reaction cut", "a deliberate reaction cut"),
            "MATCH_CUT": ("authorized motivated match cut", "authorized match cut", "a motivated match cut"),
            "DISSOLVE": ("authorized dissolve", "a dissolve"),
            "AUDIO_CROSSFADE": ("authorized audio crossfade", "an audio crossfade"),
        }
        missing_transition = [
            value for value in (shot.transition_in, shot.transition_out)
            if not any(phrase in detailed for phrase in transition_phrases[value])
        ]
        rows.append(_row(
            "DIRECTOR_TRANSITION_INTENT", RequirementLevel.REQUIRED,
            VerificationStatus.VERIFIED_DETERMINISTIC if not missing_transition else VerificationStatus.MISSING,
            VerificationMethod.EXACT_TEXT, destination="detailed_description",
            source_path="spec.shot_intent.transition_in / transition_out",
            detail=(
                "transition intent is represented by the SceneDirectorPlan language."
                if not missing_transition else "explicit transition intent is not represented in the live prompt."
            ),
        ))

    blocking = tuple(spec.spatial_blocking)
    if not blocking:
        rows.append(_row(
            "DIRECTOR_SPATIAL_BLOCKING", RequirementLevel.NOT_APPLICABLE,
            VerificationStatus.NOT_APPLICABLE, VerificationMethod.SECTION_PRESENCE,
            detail="no structured SpatialBlockingIntent authored on this Clip.",
        ))
    else:
        missing_blocking = [
            item.subject_index for item in blocking
            if (
                f"Subject {item.subject_index}" not in detailed
                or (
                    item.horizontal_zone != "UNSPECIFIED"
                    and item.horizontal_zone.lower()
                    not in detailed.split(f"Subject {item.subject_index}", 1)[1].split("|", 1)[0].lower()
                )
                or (
                    item.depth_zone != "UNSPECIFIED"
                    and item.depth_zone.lower()
                    not in detailed.split(f"Subject {item.subject_index}", 1)[1].split("|", 1)[0].lower()
                )
            )
        ]
        rows.append(_row(
            "DIRECTOR_SPATIAL_BLOCKING", RequirementLevel.REQUIRED,
            VerificationStatus.MISSING if missing_blocking else VerificationStatus.VERIFIED_DETERMINISTIC,
            VerificationMethod.STRUCTURAL_COMPILER_TRACE, destination="detailed_description",
            source_path="spec.spatial_blocking",
            detail=(
                f"blocking for Subject indexes {missing_blocking} is missing from the live prompt."
                if missing_blocking else "all authored structured blocking reaches the live prompt."
            ),
        ))

    # -- DIALOGUE_EXACT_SEGMENT ---------------------------------------------
    ordered_turns = sorted(spec.dialogue_turns, key=lambda t: t.order)
    if not ordered_turns:
        rows.append(_row(
            "DIALOGUE_EXACT_SEGMENT", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
            VerificationMethod.SECTION_PRESENCE,
            detail="no dialogue_turns on this Clip -- genuine NO_DIALOGUE Clip.",
        ))
        rows.append(_row(
            "DIALOGUE_TURN_DELIVERY", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
            VerificationMethod.SECTION_PRESENCE, detail="no dialogue_turns on this Clip.",
        ))
    else:
        missing_turns = [
            t for t in ordered_turns if f"<d>[{t.language}] {t.text}</d>" not in detailed
        ]
        rows.append(_row(
            "DIALOGUE_EXACT_SEGMENT", RequirementLevel.REQUIRED,
            VerificationStatus.MISSING if missing_turns else VerificationStatus.VERIFIED_DETERMINISTIC,
            VerificationMethod.EXACT_TEXT, destination="detailed_description",
            source_path="spec.dialogue_turns",
            detail=(
                f"{len(missing_turns)} of {len(ordered_turns)} turn(s) missing their exact <d> fragment."
                if missing_turns else f"all {len(ordered_turns)} turn(s) present, exact text, tagged form."
            ),
        ))
        # turn order
        indices = [detailed.index(f"<d>[{t.language}] {t.text}</d>") for t in ordered_turns if f"<d>[{t.language}] {t.text}</d>" in detailed]
        order_ok = indices == sorted(indices)
        rows.append(_row(
            "DIALOGUE_ORDER", RequirementLevel.REQUIRED,
            VerificationStatus.VERIFIED_DETERMINISTIC if order_ok else VerificationStatus.MISSING,
            VerificationMethod.STRUCTURAL_COMPILER_TRACE, destination="detailed_description",
            detail="dialogue turns appear in authored order." if order_ok else "dialogue turns are out of authored order in the rendered prompt.",
        ))
        # speaker-dialogue association: each turn's tagged fragment must be
        # immediately preceded by that turn's own speaker's Subject/token.
        mismatches = []
        for turn in ordered_turns:
            binding = next((b for b in spec.bindings if b.speaker_key == turn.speaker_key), None)
            if binding is None:
                mismatches.append(turn.order)
                continue
            fragment = f"<d>[{turn.language}] {turn.text}</d>"
            idx = detailed.find(fragment)
            if idx == -1 or f"<Subject {binding.subject_index}>" not in detailed[:idx][-200:]:
                mismatches.append(turn.order)
        rows.append(_row(
            "SPEAKER_DIALOGUE_ASSOCIATION", RequirementLevel.REQUIRED,
            VerificationStatus.MISSING if mismatches else VerificationStatus.VERIFIED_DETERMINISTIC,
            VerificationMethod.EXACT_BINDING, destination="detailed_description",
            detail=f"turn(s) with unresolved speaker->Subject association: {mismatches}" if mismatches else "every turn's <d> fragment is immediately preceded by its own speaker's <Subject N> tag.",
        ))
        # LF2-R4T-F14-G-R sec.14/22: delivery is authored performance
        # direction (system_prompts.py: "you decide only the dramatic
        # moment, delivery and surrounding performance"), distinct from the
        # exact dialogue text -- rendered as a parenthetical immediately
        # before the turn's <d> fragment (h3_execution_prompt.py::_delivery_prefix).
        turns_with_delivery = [
            t for t in ordered_turns
            if getattr(t, "delivery", ()) or getattr(t, "speech_rate", None) or getattr(t, "delivery_intent", None)
        ]
        if not turns_with_delivery:
            rows.append(_row(
                "DIALOGUE_TURN_DELIVERY", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
                VerificationMethod.SECTION_PRESENCE, detail="no dialogue turn authored a delivery direction.",
            ))
        else:
            def _expected_delivery_fragment(t: Any) -> str:
                rate = getattr(t, "speech_rate", None)
                intent = getattr(t, "delivery_intent", None)
                if rate is not None:
                    return f"(speech rate: {speech_rate_prose(rate)}) "
                if intent is not None:
                    return f"(delivery: {delivery_intent_prose(intent)}) "
                return f"(delivery: {', '.join(t.delivery)}) "

            missing_delivery = [
                t for t in turns_with_delivery
                if _expected_delivery_fragment(t) not in detailed
            ]
            rows.append(_row(
                "DIALOGUE_TURN_DELIVERY", RequirementLevel.REQUIRED,
                VerificationStatus.MISSING if missing_delivery else VerificationStatus.VERIFIED_DETERMINISTIC,
                VerificationMethod.EXACT_TEXT, destination="detailed_description",
                detail=(
                    f"turn(s) missing their delivery prefix: {[t.order for t in missing_delivery]}" if missing_delivery
                    else f"all {len(turns_with_delivery)} turn(s) with authored delivery have their prefix rendered."
                ),
            ))

    # -- PERFORMANCE / INTERRUPTION ----------------------------------------
    directed_turns = [
        turn for turn in ordered_turns
        if any(
            str(getattr(turn, field, "") or "").strip()
            for field in (
                "performance_intent", "subtext", "listener_behavior",
                "relationship_delta_target", "body_action",
            )
        )
    ]
    if not directed_turns:
        rows.append(_row(
            "DIALOGUE_PERFORMANCE_DIRECTION", RequirementLevel.NOT_APPLICABLE,
            VerificationStatus.NOT_APPLICABLE, VerificationMethod.SECTION_PRESENCE,
            detail="no per-turn performance, subtext, listener, relationship, or body-action direction authored.",
        ))
    else:
        missing_direction = [
            turn.order for turn in directed_turns
            if not all(
                not getattr(turn, field, "") or str(getattr(turn, field)).strip() in detailed
                for field in (
                    "performance_intent", "subtext", "listener_behavior",
                    "relationship_delta_target", "body_action",
                )
            )
        ]
        rows.append(_row(
            "DIALOGUE_PERFORMANCE_DIRECTION", RequirementLevel.REQUIRED,
            VerificationStatus.MISSING if missing_direction else VerificationStatus.VERIFIED_DETERMINISTIC,
            VerificationMethod.EXACT_TEXT, destination="detailed_description",
            source_path="spec.dialogue_turns performance fields",
            detail=(f"performance direction missing for turn(s) {missing_direction}."
                    if missing_direction else "all authored per-turn performance direction reaches the live prompt."),
        ))
    interruption_turns = [
        turn for turn in ordered_turns
        if getattr(turn, "utterance_state", "COMPLETE") != "COMPLETE"
        or getattr(turn, "interrupts_turn_order", None) is not None
    ]
    if not interruption_turns:
        rows.append(_row(
            "DIALOGUE_INTERRUPTION_SEMANTICS", RequirementLevel.NOT_APPLICABLE,
            VerificationStatus.NOT_APPLICABLE, VerificationMethod.SECTION_PRESENCE,
            detail="no interrupted or trailing-off utterance authored.",
        ))
    else:
        missing_interruption = []
        for turn in interruption_turns:
            state = getattr(turn, "utterance_state", "COMPLETE")
            if state == "INTERRUPTED" and "do not invent its missing ending" not in detailed:
                missing_interruption.append(turn.order)
            if state == "TRAILING_OFF" and "do not complete or paraphrase it" not in detailed:
                missing_interruption.append(turn.order)
            target = getattr(turn, "interrupts_turn_order", None)
            if target is not None and f"interrupts unfinished turn {target}" not in detailed:
                missing_interruption.append(turn.order)
        rows.append(_row(
            "DIALOGUE_INTERRUPTION_SEMANTICS", RequirementLevel.REQUIRED,
            VerificationStatus.MISSING if missing_interruption else VerificationStatus.VERIFIED_DETERMINISTIC,
            VerificationMethod.EXACT_TEXT, destination="detailed_description",
            source_path="spec.dialogue_turns.utterance_state / interrupts_turn_order",
            detail=(f"interruption semantics missing for turn(s) {sorted(set(missing_interruption))}."
                    if missing_interruption else "unfinished and interruption semantics reach the live prompt."),
        ))

    # -- SPEAKER_VOICE_MOUTH_IDENTITY ----------------------------------------
    speaking_bindings = [b for b in present if b.speaker_key in active_speakers]
    # Every speaking Subject's own speaker-token
    # ("(Sn)") must appear in the prompt text at all (proves the compiler
    # emitted a stable, non-screen-position speaker token for them).
    if not speaking_bindings:
        rows.append(_row(
            "SPEAKER_VOICE_MOUTH_IDENTITY", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
            VerificationMethod.SECTION_PRESENCE, detail="no active speakers this Clip.",
        ))
    else:
        # LF2-R4T-F15-G-P2.1: (Sx) is H3-target-local, assigned by actual
        # vocal-event order in THIS Clip (build_h3_speaker_token_map), never
        # derived directly from the backend speaker_key digit -- a Clip
        # where speaker_key "s2" speaks first legitimately renders (S1) for
        # "s2", not (S2). Reuse the SAME map the renderer used, not a
        # second independent re-derivation that can disagree with it.
        speaker_tokens = build_h3_speaker_token_map(spec)
        unresolved = [
            b for b in speaking_bindings
            if b.speaker_key not in speaker_tokens
            or not re.search(re.escape(speaker_tokens[b.speaker_key]), detailed, re.I)
        ]
        rows.append(_row(
            "SPEAKER_VOICE_MOUTH_IDENTITY", RequirementLevel.REQUIRED,
            VerificationStatus.MISSING if unresolved else VerificationStatus.VERIFIED_DETERMINISTIC,
            VerificationMethod.EXACT_BINDING, destination="detailed_description",
            detail=(
                f"speaker(s) missing a stable speaker token in the rendered prompt: {[b.speaker_key for b in unresolved]}"
                if unresolved else "every active speaker has a stable (Sn) token bound to its Subject in the live prompt."
            ),
        ))

    # -- LISTENER_MOUTH_BEHAVIOR ----------------------------------------------
    # LF2-R4T-F14-G-R: G's fix protected only a Subject who NEVER speaks in
    # the Clip (a permanent bystander). That is insufficient for a genuine
    # A -> B -> A exchange -- during B's turn, A is a listener too, even
    # though A also speaks earlier/later in the same Clip. REQUIRED whenever
    # more than one present Subject exists in a SPEECH-mode Clip, regardless
    # of whether every present Subject eventually speaks.
    if execution_result.mode == "SILENT" or len(present) <= 1:
        rows.append(_row(
            "LISTENER_MOUTH_BEHAVIOR", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
            VerificationMethod.SECTION_PRESENCE,
            detail="SILENT Clip (no active speaker distinction) or only one present Subject (nothing to listen).",
        ))
    else:
        has_note = "keeps their lips fully closed" in detailed
        rows.append(_row(
            "LISTENER_MOUTH_BEHAVIOR", RequirementLevel.REQUIRED,
            VerificationStatus.VERIFIED_DETERMINISTIC if has_note else VerificationStatus.MISSING,
            VerificationMethod.EXACT_TEXT, destination="detailed_description",
            detail=(
                "turn-scoped listener lips-closed rule present for this multi-Subject SPEECH Clip."
                if has_note else "more than one present Subject exists but no listener lips-closed rule was found."
            ),
        ))

    # -- SPEAKER_HANDOFF_SEMANTIC ---------------------------------------------
    if execution_result.mode != "SPEECH" or len(set(execution_result.active_speakers)) <= 1:
        rows.append(_row(
            "SPEAKER_HANDOFF_SEMANTIC", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
            VerificationMethod.SECTION_PRESENCE,
            detail="not a SPEECH Clip, or only one distinct active speaker (same-speaker continuation -- no fake handoff instruction expected).",
        ))
    else:
        has_handoff = "the previous speaker's mouth closes" in detailed
        rows.append(_row(
            "SPEAKER_HANDOFF_SEMANTIC", RequirementLevel.REQUIRED,
            VerificationStatus.VERIFIED_DETERMINISTIC if has_handoff else VerificationStatus.MISSING,
            VerificationMethod.EXACT_TEXT, destination="detailed_description",
            detail=(
                "handoff behavioral rule present for this multi-speaker Clip."
                if has_handoff else "more than one distinct active speaker exists but no handoff rule was found."
            ),
        ))

    # -- NO_DIALOGUE_SILENCE_CONTRACT -----------------------------------------
    if execution_result.mode != "SILENT":
        rows.append(_row(
            "NO_DIALOGUE_SILENCE_CONTRACT", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
            VerificationMethod.SECTION_PRESENCE, detail="not a SILENT-mode Clip.",
        ))
    else:
        leak = any(tok in detailed for tok in ("<d>", "<Audio")) or any(tok in soundscape for tok in ("<d>", "<Audio"))
        rows.append(_row(
            "NO_DIALOGUE_SILENCE_CONTRACT", RequirementLevel.REQUIRED,
            VerificationStatus.MISSING if leak else VerificationStatus.VERIFIED_DETERMINISTIC,
            VerificationMethod.STRUCTURAL_COMPILER_TRACE, destination="detailed_description",
            detail="no <d>/<Audio> speech structure leaked into a SILENT prompt." if not leak else "SILENT prompt leaked a speech structure.",
        ))

    # -- INTENTIONAL_VOCAL_EVENTS ---------------------------------------------
    if not spec.intentional_vocal_events:
        rows.append(_row(
            "INTENTIONAL_VOCAL_EVENTS", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
            VerificationMethod.SECTION_PRESENCE, detail="no intentional_vocal_events authored.",
        ))
        rows.append(_row(
            "INTENTIONAL_VOCAL_EVENT_OWNER_BINDING", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
            VerificationMethod.SECTION_PRESENCE, detail="no intentional_vocal_events authored.",
        ))
    else:
        missing_events = [e for e in spec.intentional_vocal_events if e.strip() and e.strip().casefold() not in soundscape.casefold()]
        rows.append(_row(
            "INTENTIONAL_VOCAL_EVENTS", RequirementLevel.REQUIRED,
            VerificationStatus.MISSING if missing_events else VerificationStatus.VERIFIED_DETERMINISTIC,
            VerificationMethod.EXACT_TEXT, destination="overall_soundscape", source_path="spec.intentional_vocal_events",
            detail=f"event(s) not found in overall_soundscape: {missing_events}" if missing_events else "all authored vocal events appear in overall_soundscape.",
        ))
        # LF2-R4T-F14-G-R sec.15/16/17: event CONTENT and event OWNER
        # (character-produced vs environmental) are separate obligations.
        # intentional_vocal_events carries no explicit speaker-identity
        # field -- no fabrication. Safe deterministic policy: exactly ONE
        # possible authorized vocal owner (one present binding) -> bind to
        # it deterministically. More than one possible owner with no
        # explicit identity -> unresolved HARD ambiguity (MISSING, blocks --
        # never guessed which Character produced it).
        if len(present) == 1:
            rows.append(_row(
                "INTENTIONAL_VOCAL_EVENT_OWNER_BINDING", RequirementLevel.REQUIRED,
                VerificationStatus.VERIFIED_DETERMINISTIC, VerificationMethod.EXACT_BINDING,
                source_path="spec.intentional_vocal_events",
                detail=f"exactly one present Subject ({present[0].speaker_key}) -- deterministic sole owner, no ambiguity possible.",
            ))
        else:
            rows.append(_row(
                "INTENTIONAL_VOCAL_EVENT_OWNER_BINDING", RequirementLevel.REQUIRED,
                VerificationStatus.MISSING, VerificationMethod.EXACT_BINDING,
                source_path="spec.intentional_vocal_events",
                detail=(
                    f"{len(present)} present Subjects, no explicit speaker identity on the vocal event -- "
                    "unresolved hard ambiguity (which Character produced it is not determinable without "
                    "fabrication); this policy intentionally treats a genuinely environmental/non-character "
                    "sound the same way when authored via this field, since the schema cannot distinguish "
                    "them -- BLOCKS rather than guesses."
                ),
            ))

    # -- ENVIRONMENT_TEMPORAL_AUTHORITY ---------------------------------------
    # LF2-R4T-F14-G-R: verified per-VALUE (each non-empty value from the
    # supplied `environment_authority` dict must appear somewhere in
    # detailed_description), not by reconstructing and exact-matching an
    # entire composed "key=value; key2=value2" string. A real production
    # caller's `environment_authority` (e.g. `contract_input.get(...)`) can
    # legitimately be a different projection/shape than the dict actually
    # used at compile time (`packet.current_temporal_authority`) -- this
    # check must not manufacture a false MISSING purely from that shape
    # difference while the real compiled prompt is perfectly correct.
    _denied_coverage_keys = frozenset(
        {
            "evidence",
            "source_candidate_id",
            "source_clip_id",
            "candidate_id",
            "rendered_video_sha256",
            "workflow_role",
            "confirmation_mode",
            "transition_authorized",
            "provenance",
            "ending_state_provenance",
            "story_state",
            "active_speaker_at_boundary",
            "speaker_boundary",
            "source",
            "future_arc_excluded_from_current_prompt",
            "episode_style_hash",
            "scene_id",
            "clip_id",
            "episode_id",
            "project_id",
            "act_id",
            "beat_id",
            "clip_scene_id",
        }
    )
    env_values = (
        [
            str(value)
            for key, value in environment_authority.items()
            if key.casefold() not in _denied_coverage_keys
            and value not in (None, "", [], {})
            and not isinstance(value, (bool, dict, list))
            and not re.fullmatch(r"[0-9a-f]{32,64}", str(value), re.I)
            and not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", str(value), re.I)
        ]
        if environment_authority else []
    )
    if not env_values:
        rows.append(_row(
            "ENVIRONMENT_TEMPORAL_AUTHORITY", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
            VerificationMethod.SECTION_PRESENCE, detail="no current environment/temporal authority supplied.",
        ))
    else:
        missing_values = [value for value in env_values if value not in detailed]
        rows.append(_row(
            "ENVIRONMENT_TEMPORAL_AUTHORITY", RequirementLevel.REQUIRED,
            VerificationStatus.MISSING if missing_values else VerificationStatus.VERIFIED_DETERMINISTIC,
            VerificationMethod.EXACT_TEXT, destination="detailed_description",
            source_path="environment_authority",
            detail=(
                f"authority value(s) not found in detailed_description: {missing_values}" if missing_values
                else "every non-empty environment authority value appears in detailed_description (fixed in "
                "F14-G: previously SILENT-mode only)."
            ),
        ))

    # -- CONTINUITY_ENDING_STATE / CONTINUITY_AUTHORED_INSTRUCTION -----------
    # LF2-R4T-F14-G-R: split into two distinct obligations. The Clip's own
    # closing-state text (spec.ending_state) was already verified against
    # detailed_description (unchanged). spec.continuity's OWN authored text
    # previously had zero consumer anywhere -- fixed via
    # _continuity_retention_line into retention_analysis. Both are REQUIRED
    # for every Clip (both fields are min_length=1 on ClipSpec) -- neither
    # forced NOT_APPLICABLE to dodge the check.
    retention = sections.get("retention_analysis", "")
    rows.append(_row(
        "CONTINUITY_ENDING_STATE", RequirementLevel.REQUIRED,
        VerificationStatus.VERIFIED_DETERMINISTIC if spec.ending_state and spec.ending_state in detailed else VerificationStatus.MISSING,
        VerificationMethod.EXACT_TEXT, destination="detailed_description", source_path="spec.ending_state",
        source_value=spec.ending_state,
        detail="spec.ending_state (this Clip's own closing state) appears verbatim in detailed_description.",
    ))
    rows.append(_row(
        "CONTINUITY_AUTHORED_INSTRUCTION", RequirementLevel.REQUIRED,
        VerificationStatus.VERIFIED_DETERMINISTIC if spec.continuity and spec.continuity in retention else VerificationStatus.MISSING,
        VerificationMethod.EXACT_TEXT, destination="retention_analysis", source_path="spec.continuity",
        source_value=spec.continuity,
        detail=(
            "spec.continuity's own authored text appears verbatim in retention_analysis, alongside (never "
            "replacing) the generic per-Subject 'fully_preserved' identity-lock lines."
        ),
    ))

    # -- EXPECTED_ENDING_HANDOFF (this Clip's own target, distinct from CANONICAL_ENTRY_STATE) --
    rows.append(_row(
        "EXPECTED_ENDING_HANDOFF", RequirementLevel.REQUIRED,
        VerificationStatus.VERIFIED_DETERMINISTIC if spec.ending_state and spec.ending_state in detailed else VerificationStatus.MISSING,
        VerificationMethod.EXACT_TEXT, destination="detailed_description", source_path="spec.ending_state",
        detail="this Clip's own target/closing ending_state (guides generation) -- distinct obligation from CANONICAL_ENTRY_STATE (the NEXT Clip's actual approved entry authority); never conflate the two.",
    ))

    # -- AMBIENCE_FOLEY ----------------------------------------------------
    # V2 content policy strips lexical-speech framing ("under the dialogue",
    # "while they talk") from overall_soundscape (_v2_soundscape_line) --
    # normalize the expected source value the same way before matching, so
    # this obligation verifies the real ambience content actually reached
    # the prompt rather than requiring the raw pre-clean phrase verbatim.
    expected_audio = (
        _v2_soundscape_line(spec.audio)
        if execution_result.prompt_profile == H3_OFFICIAL_NATIVE_REF2VA_V2
        else spec.audio
    )
    rows.append(_row(
        "AMBIENCE_FOLEY", RequirementLevel.REQUIRED,
        VerificationStatus.VERIFIED_DETERMINISTIC if expected_audio and expected_audio in soundscape else VerificationStatus.MISSING,
        VerificationMethod.EXACT_TEXT, destination="overall_soundscape", source_path="spec.audio",
        source_value=spec.audio,
        detail="spec.audio must appear in overall_soundscape (ClipSpec requires audio to be non-empty).",
    ))

    # -- MUSIC_INTENT -------------------------------------------------------
    rows.append(_row(
        "MUSIC_INTENT", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
        VerificationMethod.SECTION_PRESENCE,
        detail=(
            "non_diegetic_music is unconditionally 'N/A' in both branches of project_h3_execution_prompt "
            "(lines emitting the literal section are identical for SILENT/SPEECH); ClipSpec has no authored "
            "music field and spec.audio's own field description/system-prompt usage is ambience/foley only "
            "-- confirmed NOT_APPLICABLE for every Clip today, not a gap."
        ),
    ))

    # -- REFERENCE_VOICE_ROLES -----------------------------------------------
    # LF2-R4T-F14-G-R sec.7/10/11: reuse BOTH existing real production
    # authorities -- never rebuild pairwise verification inside this module.
    # `reference_authority` (voice_authority.py::build_reference_authority_evidence)
    # already proves, per binding, that Subject<->Picture and Subject<->Audio
    # PAIRS match (not merely that each reference exists independently) via
    # its own per-binding `valid` flags collapsed into one top-level `valid`
    # bool. `speaker_voice_authority` (build_voice_authority_evidence)
    # separately proves the staged Audio reference actually reached the real
    # submitted ComfyUI api graph. Both are HARD (see HARD_OBLIGATION_KEYS)
    # -- NOT_DETERMINISTICALLY_VERIFIABLE here blocks like MISSING; a
    # speaker/voice/reference identity check is never allowed to silently
    # pass by omission.
    if speaker_voice_authority is None or reference_authority is None:
        missing_sources = [
            name for name, value in (("reference_authority", reference_authority), ("speaker_voice_authority", speaker_voice_authority))
            if value is None
        ]
        rows.append(_row(
            "REFERENCE_VOICE_ROLES", RequirementLevel.REQUIRED, VerificationStatus.NOT_DETERMINISTICALLY_VERIFIABLE,
            VerificationMethod.EXACT_REFERENCE_IDENTITY,
            detail=f"not supplied to this evaluation call: {missing_sources} -- this is a HARD obligation, so this blocks rather than passing silently.",
        ))
    else:
        reference_ok = bool(reference_authority.get("valid", False))
        voice_ok = bool(speaker_voice_authority.get("valid", False))
        rows.append(_row(
            "REFERENCE_VOICE_ROLES", RequirementLevel.REQUIRED,
            VerificationStatus.VERIFIED_DETERMINISTIC if reference_ok and voice_ok else VerificationStatus.MISSING,
            VerificationMethod.EXACT_REFERENCE_IDENTITY, source_path="reference_authority + speaker_voice_authority",
            detail=(
                f"reference_authority.valid={reference_ok}, speaker_voice_authority.valid={voice_ok} "
                f"(errors: {list(reference_authority.get('errors') or [])})"
            ),
        ))

    # -- OPTIONAL / HUMAN_ADVISORY narrative-annotation fields --------------
    # subtext/emotional_goal/relationship_change/information_change: present
    # on ClipSpec, nullable, no min_length -- their ONLY consumer anywhere is
    # quality_gate.py's placeholder-content check (never a prompt-compiler
    # consumer). system_prompts.py explicitly instructs the model that
    # "relationship dynamics influence subtext, not mandatory exposition" --
    # i.e. these fields are meant to inform the model's OTHER authored prose
    # (actions/dialogue), not to be independently rendered. This is real
    # architectural evidence for advisory-only classification (per the
    # binding correction's own exception clause), not a convenience dodge:
    # when populated, they are honestly reported VERIFIED via the same
    # placeholder-content quality-gate mechanism that already exists for
    # exactly these four fields -- never silently marked "reached the prompt."
    for field_name in ("subtext", "emotional_goal", "relationship_change", "information_change"):
        value = getattr(spec, field_name)
        if not value:
            rows.append(_row(
                f"NARRATIVE_ANNOTATION.{field_name}", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
                VerificationMethod.SECTION_PRESENCE, source_path=f"spec.{field_name}",
                detail=f"{field_name} not authored on this Clip.",
            ))
            continue
        gate_key = "DIALOGUE_PLACEHOLDER_CONTENT"
        raw_stage = (quality_gate_report or {}).get("stages", {}).get(gate_key) if quality_gate_report else None
        stage: dict[str, Any] = raw_stage if isinstance(raw_stage, dict) else {}
        gate_checked = isinstance(raw_stage, dict)
        rows.append(_row(
            f"NARRATIVE_ANNOTATION.{field_name}", RequirementLevel.OPTIONAL,
            VerificationStatus.VERIFIED_DETERMINISTIC if gate_checked and stage.get("status") == "PASS"
            else (VerificationStatus.NOT_DETERMINISTICALLY_VERIFIABLE if not gate_checked else VerificationStatus.MISSING),
            VerificationMethod.PRE_COMPILE_QUALITY_GATE_AUTHORING_VALIDATION,
            source_path=f"spec.{field_name}", source_value=value,
            detail=(
                f"{field_name} is populated but has NO prompt-section destination in the live compiler "
                "(confirmed: zero consumers outside quality_gate.py's placeholder-content check across the "
                "whole repository); system_prompts.py instructs the model to express relationship dynamics "
                "THROUGH subtext in dialogue/actions, not as separate exposition -- classified OPTIONAL/"
                "advisory-only for direct prompt projection on that documented architectural basis, verified "
                f"via the existing {gate_key} quality-gate stage rather than prompt-text presence."
            ),
        ))

    return H3PromptSemanticCoverageReport(
        coverage_schema_version=COVERAGE_SCHEMA_VERSION,
        coverage_stage=coverage_stage,
        clip_id=clip_id, candidate_id=candidate_id,
        execution_prompt_sha256=execution_result.sha256,
        source_spec_semantic_sha256=_sha256(json.dumps(spec.model_dump(mode="json"), sort_keys=True)),
        speaker_voice_authority_sha256=(
            _sha256(json.dumps(dict(speaker_voice_authority), sort_keys=True, default=str))
            if speaker_voice_authority is not None else None
        ),
        reference_authority_sha256=(
            _sha256(json.dumps(dict(reference_authority), sort_keys=True, default=str))
            if reference_authority is not None else None
        ),
        rows=tuple(rows),
    )


def evaluate_dialogue_arc_segment_coverage(
    segment: Mapping[str, Any], *,
    materialized_purpose: str, materialized_story_intent: str,
    materialized_actions: str, materialized_camera: str, materialized_ending_state: str,
    is_silent_segment: bool,
) -> tuple[SemanticCoverageRow, ...]:
    """Audits every ``DialogueArcSegmentPlan`` creative field's propagation
    ALL THE WAY to the live H3 prompt (not merely into the materialized
    ``LLMClipProposal``/``ClipSpec`` fields -- LF2-R4T-F14-G-R sec.2/7: a
    field reaching ``ClipSpec`` is NOT equivalent to it reaching H3, since
    several ``ClipSpec`` fields (``purpose``/``story_intent``, previously)
    had zero prompt-compiler consumer). Read-only: never mutates ``segment``
    or the materialized values.

    A durable DialogueArc segment (segment 2+, no fresh full creative
    generation call) is architecturally different from a standalone Clip's
    top-level narrative-annotation fields: ``segment.subtext`` and
    ``segment.relationship_delta_target`` are RENDER-FACING performance
    direction for that segment (architecture decision, G-R sec.5/6) and are
    verified against the merged actions/performance channel here -- this
    does NOT change the top-level, standalone ``NARRATIVE_ANNOTATION.*``
    classification for an ordinary Clip's own fresh-generated fields.
    """

    rows: list[SemanticCoverageRow] = []

    def _field(name: str) -> str:
        return str(segment.get(name) or "").strip()

    micro_objective = _field("micro_objective")
    if not micro_objective:
        rows.append(_row(
            "ARC_SEGMENT.micro_objective", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
            VerificationMethod.SECTION_PRESENCE, source_path="segment.micro_objective",
            detail="not authored on this segment.",
        ))
    else:
        # LF2-R4T-F14-G-R: micro_objective maps into
        # LLMClipProposal.purpose/.story_intent (planning.py), which now
        # (SCHEDULED_DRAMATIC_OBJECTIVE fix) reach detailed_description
        # verbatim -- verified here against the ACTUAL materialized
        # purpose/story_intent text, not merely non-empty presence.
        reached = micro_objective in materialized_purpose or micro_objective in materialized_story_intent
        rows.append(_row(
            "ARC_SEGMENT.micro_objective", RequirementLevel.REQUIRED,
            VerificationStatus.VERIFIED_DETERMINISTIC if reached else VerificationStatus.MISSING,
            VerificationMethod.EXACT_TEXT, destination="detailed_description (via purpose/story_intent)",
            source_path="segment.micro_objective",
            detail=(
                "reaches the materialized purpose/story_intent text, which SCHEDULED_DRAMATIC_OBJECTIVE "
                "verifies reaches detailed_description verbatim." if reached
                else "micro_objective does not appear in the materialized purpose or story_intent text."
            ),
        ))

    camera_intent = _field("camera_intent")
    rows.append(_row(
        "ARC_SEGMENT.camera_intent",
        RequirementLevel.REQUIRED if camera_intent else RequirementLevel.NOT_APPLICABLE,
        VerificationStatus.VERIFIED_DETERMINISTIC if not camera_intent or camera_intent == materialized_camera else VerificationStatus.MISSING,
        VerificationMethod.EXACT_TEXT, destination="detailed_description", source_path="segment.camera_intent",
        detail="maps to LLMClipProposal.camera (planning.py:613) -- verified consumer.",
    ))

    expected_handoff = _field("expected_handoff")
    rows.append(_row(
        "ARC_SEGMENT.expected_handoff",
        RequirementLevel.REQUIRED if expected_handoff else RequirementLevel.NOT_APPLICABLE,
        VerificationStatus.VERIFIED_DETERMINISTIC if not expected_handoff or expected_handoff == materialized_ending_state else VerificationStatus.MISSING,
        VerificationMethod.EXACT_TEXT, destination="detailed_description", source_path="segment.expected_handoff",
        detail="maps to LLMClipProposal.ending_state (planning.py:618) -- verified consumer.",
    ))

    # LF2-R4T-F14-G-R sec.5/6/8: listener_behavior, performance_intent,
    # segment subtext, and relationship_delta_target are ALL merged into the
    # segment's materialized actions/performance description via one
    # coherent helper (planning.py::_merge_arc_segment_performance_direction),
    # deduplicated, preserving existing action prose, never overwriting
    # camera/ending/dialogue. Each gets its own coverage row so a real
    # per-field omission is still individually traceable.
    for field_name, destination_note in (
        ("listener_behavior", "F14-G fix, extended in G-R's unified merge helper"),
        ("performance_intent", "G-R architecture decision: performance_intent IS render-facing"),
        ("subtext", "G-R architecture decision: durable-segment subtext IS render-facing (unlike a standalone Clip's own top-level subtext)"),
        ("relationship_delta_target", "G-R architecture decision: THIS segment's performance target, never canonical relationship state"),
    ):
        value = _field(field_name)
        if not value:
            rows.append(_row(
                f"ARC_SEGMENT.{field_name}", RequirementLevel.NOT_APPLICABLE, VerificationStatus.NOT_APPLICABLE,
                VerificationMethod.SECTION_PRESENCE, source_path=f"segment.{field_name}",
                detail="not authored on this segment.",
            ))
            continue
        merged = value in materialized_actions
        rows.append(_row(
            f"ARC_SEGMENT.{field_name}", RequirementLevel.REQUIRED,
            VerificationStatus.VERIFIED_DETERMINISTIC if merged else VerificationStatus.MISSING,
            VerificationMethod.EXACT_TEXT, destination="detailed_description (via actions)",
            source_path=f"segment.{field_name}",
            detail=(
                f"{destination_note}; merges into LLMClipProposal.actions for BOTH silent and ordinary "
                "segments, deduplicated against already-present text."
                if merged else f"{field_name} was authored but not found in the materialized actions text."
            ),
        ))

    return tuple(rows)


__all__ = [
    "COVERAGE_SCHEMA_VERSION",
    "HARD_OBLIGATION_KEYS",
    "CoverageStage",
    "H3PromptSemanticCoverageReport",
    "RequirementLevel",
    "SemanticCoverageRow",
    "VerificationMethod",
    "VerificationStatus",
    "evaluate_dialogue_arc_segment_coverage",
    "evaluate_h3_prompt_semantic_coverage",
]
