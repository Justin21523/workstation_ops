from __future__ import annotations

from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import (
    FailureDomain,
    FailureOrigin,
    FailureOriginBasis,
    ProductionFailureCode,
)
from h3_studio.production.failure_router import (
    ACTION_BLOCK_SYSTEM,
    ACTION_CONTINUATION_SPLIT,
    ACTION_DIALOGUE_FIT_REPAIR,
    ACTION_HUMAN_REVIEW_REQUIRED,
    CONTEXT_SENSITIVE_FAILURE_CODES,
    base_failure_origin_for_code,
    failure_domain_for_code,
    failure_domain_mapping,
    normalize_raw_failure_code,
    resolve_failure_origin,
    route_failure,
)
from h3_studio.production.qc_policy import AutopilotMode, QCPolicyProfile
from h3_studio.production.quality_contracts import speech_adherence_result
from h3_studio.production.quality_run import (
    get_or_create_quality_run,
    record_quality_decision,
)

EXPECTED_DOMAIN = {
    **{
        code: FailureDomain.SOFTWARE_PLANNING_FAILURE
        for code in (
            ProductionFailureCode.REFERENCE_AUTHORITY_FAILED,
            ProductionFailureCode.VOICE_AUTHORITY_FAILED,
            ProductionFailureCode.CANONICAL_SOURCE_MISMATCH,
            ProductionFailureCode.REFERENCE_AUTHORITY_CONTRADICTION,
            ProductionFailureCode.COMFYUI_PROMPT_PARITY_FAILED,
            ProductionFailureCode.PROMPT_COMPILER_INVARIANT_FAILED,
            ProductionFailureCode.H3_PROMPT_COMPILATION_FAILED,
            ProductionFailureCode.DIALOGUE_DURATION_OVER_BUDGET,
            ProductionFailureCode.LLM_QUALITY_GATE_FAILED,
            ProductionFailureCode.LLM_START_FAILED,
            ProductionFailureCode.LLM_SCHEMA_INVALID,
            ProductionFailureCode.RESOURCE_TRANSITION_FAILED,
            ProductionFailureCode.DIALOGUE_REPLAN_REQUIRED,
        )
    },
    **{
        code: FailureDomain.H3_MODEL_ADHERENCE_FAILURE
        for code in (
            ProductionFailureCode.UNEXPECTED_SPEECH_DETECTED,
            ProductionFailureCode.DIALOGUE_TRUNCATED,
            ProductionFailureCode.DIALOGUE_ADHERENCE_FAILED,
            ProductionFailureCode.H3_SPEECH_ADHERENCE_FAILURE,
            ProductionFailureCode.TEMPORAL_DRIFT,
            ProductionFailureCode.VISUAL_CONTINUITY_WARNING,
            ProductionFailureCode.POST_RENDER_QC_FAILED,
            ProductionFailureCode.COMFYUI_SUBMIT_FAILED,
            ProductionFailureCode.RENDER_FAILED,
        )
    },
}

EXPECTED_ACTION = {
    **{
        code: ACTION_BLOCK_SYSTEM
        for code in (
            ProductionFailureCode.REFERENCE_AUTHORITY_FAILED,
            ProductionFailureCode.VOICE_AUTHORITY_FAILED,
            ProductionFailureCode.CANONICAL_SOURCE_MISMATCH,
            ProductionFailureCode.REFERENCE_AUTHORITY_CONTRADICTION,
            ProductionFailureCode.COMFYUI_PROMPT_PARITY_FAILED,
            ProductionFailureCode.PROMPT_COMPILER_INVARIANT_FAILED,
        )
    },
    ProductionFailureCode.H3_PROMPT_COMPILATION_FAILED: "REROLL",
    ProductionFailureCode.DIALOGUE_DURATION_OVER_BUDGET: ACTION_DIALOGUE_FIT_REPAIR,
    ProductionFailureCode.LLM_QUALITY_GATE_FAILED: "REWRITE",
    ProductionFailureCode.LLM_START_FAILED: "REROLL",
    ProductionFailureCode.LLM_SCHEMA_INVALID: "REROLL",
    ProductionFailureCode.RESOURCE_TRANSITION_FAILED: "REROLL",
    ProductionFailureCode.DIALOGUE_REPLAN_REQUIRED: "REROLL",
    ProductionFailureCode.COMFYUI_SUBMIT_FAILED: "REROLL",
    ProductionFailureCode.RENDER_FAILED: "REROLL",
    ProductionFailureCode.UNEXPECTED_SPEECH_DETECTED: "REROLL",
    ProductionFailureCode.DIALOGUE_TRUNCATED: ACTION_CONTINUATION_SPLIT,
    ProductionFailureCode.DIALOGUE_ADHERENCE_FAILED: ACTION_CONTINUATION_SPLIT,
    ProductionFailureCode.H3_SPEECH_ADHERENCE_FAILURE: ACTION_CONTINUATION_SPLIT,
    ProductionFailureCode.TEMPORAL_DRIFT: "REROLL",
    ProductionFailureCode.VISUAL_CONTINUITY_WARNING: "REROLL",
    ProductionFailureCode.POST_RENDER_QC_FAILED: "REROLL",
}

# LF2-R4T-F14-Q4: base FailureOrigin for every current code -- additive to
# EXPECTED_DOMAIN/EXPECTED_ACTION above, never replacing them. Legacy
# FailureDomain (above) is unchanged; this is the new, more precise axis.
EXPECTED_ORIGIN = {
    **{
        code: FailureOrigin.PLANNING_SOFTWARE
        for code in (
            ProductionFailureCode.REFERENCE_AUTHORITY_FAILED,
            ProductionFailureCode.VOICE_AUTHORITY_FAILED,
            ProductionFailureCode.CANONICAL_SOURCE_MISMATCH,
            ProductionFailureCode.REFERENCE_AUTHORITY_CONTRADICTION,
            ProductionFailureCode.COMFYUI_PROMPT_PARITY_FAILED,
            ProductionFailureCode.PROMPT_COMPILER_INVARIANT_FAILED,
            ProductionFailureCode.H3_PROMPT_COMPILATION_FAILED,
            ProductionFailureCode.DIALOGUE_REPLAN_REQUIRED,
        )
    },
    **{
        code: FailureOrigin.PLANNING_MODEL_OUTPUT
        for code in (
            ProductionFailureCode.LLM_QUALITY_GATE_FAILED,
            ProductionFailureCode.DIALOGUE_DURATION_OVER_BUDGET,
            ProductionFailureCode.LLM_SCHEMA_INVALID,
        )
    },
    **{
        code: FailureOrigin.EXECUTION_INFRASTRUCTURE
        for code in (
            ProductionFailureCode.LLM_START_FAILED,
            ProductionFailureCode.RESOURCE_TRANSITION_FAILED,
            ProductionFailureCode.COMFYUI_SUBMIT_FAILED,
            ProductionFailureCode.RENDER_FAILED,
        )
    },
    **{
        code: FailureOrigin.H3_MODEL_ADHERENCE
        for code in (
            ProductionFailureCode.UNEXPECTED_SPEECH_DETECTED,
            ProductionFailureCode.DIALOGUE_TRUNCATED,
            ProductionFailureCode.DIALOGUE_ADHERENCE_FAILED,
            ProductionFailureCode.H3_SPEECH_ADHERENCE_FAILURE,
            ProductionFailureCode.TEMPORAL_DRIFT,
            ProductionFailureCode.VISUAL_CONTINUITY_WARNING,
            ProductionFailureCode.POST_RENDER_QC_FAILED,
        )
    },
}


def test_every_current_failure_code_has_a_domain_and_real_route() -> None:
    assert set(EXPECTED_DOMAIN) == set(ProductionFailureCode)
    assert set(EXPECTED_ORIGIN) == set(ProductionFailureCode)
    assert set(failure_domain_mapping()) == {code.value for code in ProductionFailureCode}

    for code in ProductionFailureCode:
        decision = route_failure(code.value)
        assert decision.failure_domain is EXPECTED_DOMAIN[code]
        assert failure_domain_for_code(code.value) is EXPECTED_DOMAIN[code]
        assert decision.action == EXPECTED_ACTION[code]
        assert decision.to_dict()["failure_domain"] == EXPECTED_DOMAIN[code].value
        # LF2-R4T-F14-Q4: additive -- adding failure_origin never changes
        # action/reason/retry_action/blocking/max_attempts above. This IS
        # the UNEXPECTED_ROUTING_CHANGE_COUNT=0 proof.
        assert decision.failure_origin is EXPECTED_ORIGIN[code]
        assert base_failure_origin_for_code(code.value) is EXPECTED_ORIGIN[code]
        assert decision.to_dict()["failure_origin"] == EXPECTED_ORIGIN[code].value


def test_known_route_behavior_is_unchanged_at_budget_boundaries() -> None:
    first = route_failure(ProductionFailureCode.DIALOGUE_DURATION_OVER_BUDGET.value)
    second = route_failure(
        ProductionFailureCode.DIALOGUE_DURATION_OVER_BUDGET.value,
        prior_attempts=1,
    )
    exhausted = route_failure(
        ProductionFailureCode.DIALOGUE_DURATION_OVER_BUDGET.value,
        prior_attempts=2,
    )
    assert (first.action, first.reason, first.max_attempts) == (
        ACTION_DIALOGUE_FIT_REPAIR,
        "DIALOGUE_BUDGET_REPAIR_NOT_REROLL",
        2,
    )
    assert (second.action, second.reason, second.max_attempts) == (
        ACTION_CONTINUATION_SPLIT,
        "DIALOGUE_BUDGET_REPAIR_NOT_REROLL",
        2,
    )
    assert (exhausted.action, exhausted.reason, exhausted.blocking) == (
        ACTION_HUMAN_REVIEW_REQUIRED,
        "RETRY_BUDGET_EXHAUSTED",
        True,
    )
    assert first.failure_domain is FailureDomain.SOFTWARE_PLANNING_FAILURE
    assert second.failure_domain is FailureDomain.SOFTWARE_PLANNING_FAILURE


def test_model_adherence_failure_keeps_reroll_and_speaker_fix_behavior() -> None:
    reroll = route_failure(ProductionFailureCode.UNEXPECTED_SPEECH_DETECTED.value)
    speaker_fix = route_failure(
        ProductionFailureCode.UNEXPECTED_SPEECH_DETECTED.value,
        speaker_fix_eligible=True,
    )
    exhausted = route_failure(
        ProductionFailureCode.UNEXPECTED_SPEECH_DETECTED.value,
        prior_attempts=2,
        speaker_fix_eligible=True,
    )
    assert reroll.action == "REROLL"
    assert speaker_fix.action == "SPEAKER_FIX_5CTX"
    assert exhausted.action == ACTION_HUMAN_REVIEW_REQUIRED
    assert reroll.failure_domain is FailureDomain.H3_MODEL_ADHERENCE_FAILURE
    assert speaker_fix.failure_domain is FailureDomain.H3_MODEL_ADHERENCE_FAILURE


def test_f13_unexpected_speech_evidence_routes_as_model_adherence() -> None:
    evidence = speech_adherence_result(
        expected="I wanted to tell you the truth.",
        observed="I wanted to tell you the truth, and then I kept talking about a hidden road.",
    )
    assert evidence["status"] == "BLOCKING"
    decision = route_failure(ProductionFailureCode.H3_SPEECH_ADHERENCE_FAILURE.value)
    assert decision.failure_domain is FailureDomain.H3_MODEL_ADHERENCE_FAILURE
    assert decision.action == ACTION_CONTINUATION_SPLIT
    assert decision.action != "REWRITE"


def test_unknown_failure_is_fail_closed_and_unclassified() -> None:
    decision = route_failure("UNKNOWN_F14_E_FAILURE")
    assert decision.failure_domain is None
    assert decision.action == ACTION_HUMAN_REVIEW_REQUIRED
    assert decision.reason == "UNMAPPED_FAILURE_CODE"
    assert decision.to_dict()["failure_domain"] is None


def test_quality_run_persists_the_rollup_without_a_migration(session) -> None:
    project = Project(name="F14-E", slug="f14-e-taxonomy")
    episode = Episode(project=project, episode_number=1, title="Taxonomy")
    clip = Clip(episode=episode, clip_index=1)
    candidate = Candidate(clip=clip, candidate_number=1)
    session.add(project)
    session.commit()

    run = get_or_create_quality_run(
        session,
        project_id=project.id,
        episode_id=episode.id,
        mode=AutopilotMode.QC_ONLY,
        policy_profile=QCPolicyProfile.HUMAN_REVIEW,
        run_key="f14-e-quality-rollup",
    )
    row = record_quality_decision(
        session,
        run=run,
        candidate=candidate,
        decision="AUTO_REJECT",
        overall_status="BLOCKING",
        reason_codes=(ProductionFailureCode.UNEXPECTED_SPEECH_DETECTED.value,),
        retry_action="REROLL",
        result={"evaluator": "REAL_MODEL", "metric": 0.4},
    )

    assert row.result_json["evaluator"] == "REAL_MODEL"
    assert row.result_json["failure_domains"] == [FailureDomain.H3_MODEL_ADHERENCE_FAILURE.value]
    assert row.result_json["unclassified_failure_codes"] == []
    assert run.metrics_json["h3_model_adherence_failures"] == 1
    assert run.metrics_json["software_planning_failures"] == 0
    assert run.metrics_json["unclassified_failure_count"] == 0


# ---------------------------------------------------------------------------
# LF2-R4T-F14-Q4: FailureOrigin context-sensitive resolution, raw/normalized
# alias boundary, and evaluator-confidence/routing-equivalence proofs.
# ---------------------------------------------------------------------------


def test_dialogue_replan_required_resolves_episode_infeasibility_as_production_constraint() -> None:
    origin, basis = resolve_failure_origin(
        ProductionFailureCode.DIALOGUE_REPLAN_REQUIRED.value,
        raw_message="DIALOGUE_REPLAN_REQUIRED: EPISODE_RUNTIME_INFEASIBLE",
    )
    assert origin is FailureOrigin.PRODUCTION_CONSTRAINT
    assert basis is FailureOriginBasis.STRUCTURED_FAILURE_SUBREASON


def test_dialogue_replan_required_resolves_missing_beat_authority_as_planning_software() -> None:
    origin, basis = resolve_failure_origin(
        ProductionFailureCode.DIALOGUE_REPLAN_REQUIRED.value,
        raw_message="DIALOGUE_REPLAN_REQUIRED: Clip has no Beat authority",
    )
    assert origin is FailureOrigin.PLANNING_SOFTWARE
    assert basis is FailureOriginBasis.STRUCTURED_FAILURE_SUBREASON


def test_dialogue_replan_required_bare_message_falls_back_to_conservative_base() -> None:
    origin, basis = resolve_failure_origin(
        ProductionFailureCode.DIALOGUE_REPLAN_REQUIRED.value, raw_message="DIALOGUE_REPLAN_REQUIRED"
    )
    assert origin is FailureOrigin.PLANNING_SOFTWARE
    assert basis is FailureOriginBasis.DETERMINISTIC_FAILURE_CODE_MAPPING


def test_post_render_qc_failed_resolves_media_corrupt_as_infrastructure() -> None:
    origin, basis = resolve_failure_origin(
        ProductionFailureCode.POST_RENDER_QC_FAILED.value,
        component_evidence={"media": {"code": "MEDIA_CORRUPT", "status": "BLOCKING"}},
    )
    assert origin is FailureOrigin.EXECUTION_INFRASTRUCTURE
    assert basis is FailureOriginBasis.POST_RENDER_DETERMINISTIC_CHECK


def test_post_render_qc_failed_resolves_speech_adherence_as_h3_model_adherence() -> None:
    origin, basis = resolve_failure_origin(
        ProductionFailureCode.POST_RENDER_QC_FAILED.value,
        component_evidence={"speech_adherence": {"code": "SPEECH_ADHERENCE_FAILED", "status": "BLOCKING"}},
    )
    assert origin is FailureOrigin.H3_MODEL_ADHERENCE
    assert basis is FailureOriginBasis.POST_RENDER_DETERMINISTIC_CHECK


def test_post_render_qc_failed_without_component_evidence_falls_back_to_base() -> None:
    origin, basis = resolve_failure_origin(ProductionFailureCode.POST_RENDER_QC_FAILED.value)
    assert origin is FailureOrigin.H3_MODEL_ADHERENCE
    assert basis is FailureOriginBasis.DETERMINISTIC_FAILURE_CODE_MAPPING


def test_unambiguous_codes_resolved_origin_always_equals_base_origin() -> None:
    for code in ProductionFailureCode:
        if code in CONTEXT_SENSITIVE_FAILURE_CODES:
            continue
        origin, basis = resolve_failure_origin(code.value)
        assert origin is base_failure_origin_for_code(code.value)
        assert basis is FailureOriginBasis.DETERMINISTIC_FAILURE_CODE_MAPPING


def test_known_real_runtime_aliases_normalize_deterministically() -> None:
    cases = {
        "COMFYUI_RENDER_FAILED": ProductionFailureCode.RENDER_FAILED,
        "SUBMISSION_REJECTED": ProductionFailureCode.COMFYUI_SUBMIT_FAILED,
        "SUBMISSION_UNCERTAIN": ProductionFailureCode.COMFYUI_SUBMIT_FAILED,
        "SPEECH_ADHERENCE_FAILED": ProductionFailureCode.H3_SPEECH_ADHERENCE_FAILURE,
        "TEMPORAL_VISUAL_DRIFT_SUSPECTED": ProductionFailureCode.TEMPORAL_DRIFT,
    }
    for raw, expected in cases.items():
        observation = normalize_raw_failure_code(raw)
        assert observation.raw_failure_code == raw, "raw value must never be lost"
        assert observation.normalized_failure_code is expected
        assert observation.normalization_basis is FailureOriginBasis.DETERMINISTIC_RUNTIME_ALIAS_MAPPING


def test_unknown_raw_failure_string_stays_unresolved_and_fail_closed() -> None:
    observation = normalize_raw_failure_code("SOME_FUTURE_RUNTIME_STRING_NOBODY_HAS_SEEN")
    assert observation.raw_failure_code == "SOME_FUTURE_RUNTIME_STRING_NOBODY_HAS_SEEN"
    assert observation.normalized_failure_code is None
    assert observation.normalization_basis is None
    # Fail-closed routing behavior for an unmapped code is unchanged --
    # this boundary lives only in the evidence layer.
    decision = route_failure(observation.raw_failure_code)
    assert decision.action == ACTION_HUMAN_REVIEW_REQUIRED
    assert decision.reason == "UNMAPPED_FAILURE_CODE"


def test_canonical_codes_normalize_to_themselves() -> None:
    for code in ProductionFailureCode:
        observation = normalize_raw_failure_code(code.value)
        assert observation.normalized_failure_code is code


def test_placeholder_content_classifies_as_planning_model_output() -> None:
    """LF2-R4T-F14-Q4 sec.10/23: DIALOGUE_PLACEHOLDER_CONTENT never becomes
    its own ProductionFailureCode -- it collapses into
    qc_review_json["passed"]=False, surfacing only as
    LLM_QUALITY_GATE_FAILED, which must classify as PLANNING_MODEL_OUTPUT,
    never H3_MODEL_ADHERENCE and never EXECUTION_INFRASTRUCTURE."""
    origin = base_failure_origin_for_code(ProductionFailureCode.LLM_QUALITY_GATE_FAILED.value)
    assert origin is FailureOrigin.PLANNING_MODEL_OUTPUT
    decision = route_failure(ProductionFailureCode.LLM_QUALITY_GATE_FAILED.value)
    assert decision.action == "REWRITE"
    assert decision.failure_origin is FailureOrigin.PLANNING_MODEL_OUTPUT
