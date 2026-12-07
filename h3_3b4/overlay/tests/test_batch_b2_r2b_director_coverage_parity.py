"""Batch B2-R2B -- director scene-plan coverage/renderer normalization parity.

Covers the fix to ``h3_prompt_semantic_coverage.py``'s ``DIRECTOR_SCENE_PLAN``
check: it must compare the SAME model-facing text
``h3_execution_prompt._clean_model_facing_text`` produces for the renderer,
not the raw authored ``SceneDirectorPlan`` subfield values -- see the B2-R2A
diagnostic (``acceptance_runs/phase_b2_r2a_director_plan_diagnostic_*/``) for
the real production failure this reproduces and closes.

All fixtures use generic Character A/B naming -- no historical Luca/Alberto
hardcoding.
"""

from __future__ import annotations

from h3_studio.planning.h3_execution_prompt import (
    H3_OFFICIAL_CLEAN_REF2VA_V1,
    H3_OFFICIAL_NATIVE_REF2VA_V2,
    _clean_model_facing_text,
    project_h3_execution_prompt,
)
from h3_studio.planning.h3_prompt_semantic_coverage import (
    VerificationStatus,
    evaluate_h3_prompt_semantic_coverage,
)
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.director import SceneDirectorPlan, ShotIntent
from h3_studio.production.speaker_binding import SpeakerBinding

A = SpeakerBinding(speaker_key="a", subject_index=1, character_label="Character A", picture_slot_indexes=(1,), audio_slot_index=1)
B = SpeakerBinding(speaker_key="b", subject_index=2, character_label="Character B", picture_slot_indexes=(2,), audio_slot_index=2)

_V2_DEFAULT_COVERAGE_STRATEGY = "Keep the current story action readable in one deliberate composition."
_V2_DEFAULT_TRANSITION_GUIDANCE = "Preserve the authorized transition into and out of this Clip."


def _spec(**overrides: object) -> ClipSpec:
    payload: dict[str, object] = {
        "purpose": "advance the plan", "story_intent": "Continue the scene.",
        "style": "cinematic, late golden hour", "continuity": "continue the same authorized visual moment",
        "camera": "medium shot, minimal drift", "actions": "The subjects hold their positions.",
        "audio": "Harbor water and a soft sea breeze.", "ending_state": "The scene holds.",
        "bindings": (A, B), "present_subject_keys": ("a", "b"),
    }
    payload.update(overrides)
    return ClipSpec.model_validate(payload)


def _row(report, key: str):
    matches = [r for r in report.rows if r.obligation_key == key]
    assert len(matches) == 1, f"expected exactly one row for {key}"
    return matches[0]


def _shot_intent(**overrides: object) -> ShotIntent:
    payload: dict[str, object] = {
        "shot_purpose": "COVERAGE",
        "start_framing": "a medium two-shot of both subjects",
        "end_framing": "a medium two-shot of both subjects",
    }
    payload.update(overrides)
    return ShotIntent.model_validate(payload)


def test_clip13_normalization_regression_event_token_stripped() -> None:
    """Section 9: reproduces the exact B2-FINAL Clip 13 failure shape --
    an authored SceneDirectorPlan.visual_objective containing a literal
    Beat/event identity token that the renderer strips via
    _clean_model_facing_text before insertion. Must VERIFY, not MISSING."""
    spec = _spec(
        shot_intent=_shot_intent(),
        scene_director_plan=SceneDirectorPlan(
            visual_objective="Execute event-7: the subjects share a quiet realization.",
        ),
    )
    result = project_h3_execution_prompt(spec, prompt_profile=H3_OFFICIAL_CLEAN_REF2VA_V1)
    report = evaluate_h3_prompt_semantic_coverage(spec, result, workflow_role="CONTINUE")
    row = _row(report, "DIRECTOR_SCENE_PLAN")
    assert row.status == VerificationStatus.VERIFIED_DETERMINISTIC, row.detail


def test_genuine_missing_director_plan_still_blocks() -> None:
    """Section 10: a SceneDirectorPlan authored WITHOUT a ShotIntent never
    reaches detailed_description at all (director_prose is only invoked
    when spec.shot_intent is not None) -- a genuine, real omission that
    must still report MISSING, proving the fix does not turn this check
    into an unconditional pass."""
    spec = _spec(
        shot_intent=None,
        scene_director_plan=SceneDirectorPlan(
            visual_objective="A distinctive visual objective that never gets rendered anywhere.",
        ),
    )
    result = project_h3_execution_prompt(spec)
    report = evaluate_h3_prompt_semantic_coverage(spec, result, workflow_role="CONTINUE")
    row = _row(report, "DIRECTOR_SCENE_PLAN")
    assert row.status == VerificationStatus.MISSING, row.detail


def test_director_normalization_parity_across_subfields() -> None:
    """Section 11: for representative subfields containing tokens
    _clean_model_facing_text removes, the raw value is a substring of
    the checker's CLEANED comparison value, and that cleaned value alone
    is what the renderer and the checker both agree reached
    detailed_description."""
    plan = SceneDirectorPlan(
        visual_objective="Execute event-3: a distinctive objective phrase.",
        spatial_continuity_guidance="event-3 continuity guidance phrase unique to this test.",
    )
    spec = _spec(shot_intent=_shot_intent(), scene_director_plan=plan)
    result = project_h3_execution_prompt(spec, prompt_profile=H3_OFFICIAL_CLEAN_REF2VA_V1)
    for raw_value in (plan.visual_objective, plan.spatial_continuity_guidance):
        cleaned = _clean_model_facing_text(raw_value)
        assert raw_value != cleaned, "fixture must actually exercise cleaning"
        assert raw_value not in result.text
        assert cleaned in result.text
    report = evaluate_h3_prompt_semantic_coverage(spec, result, workflow_role="CONTINUE")
    row = _row(report, "DIRECTOR_SCENE_PLAN")
    assert row.status == VerificationStatus.VERIFIED_DETERMINISTIC, row.detail


def test_v2_coverage_strategy_exemption_matches_renderer_regardless_of_subjects_framed() -> None:
    """Section 12: director_prose_v2 drops coverage_strategy whenever it is
    exactly the V2 default phrase, UNCONDITIONALLY -- not only when
    ShotIntent.subjects_framed happens to be populated. The coverage
    checker's exemption must match that (no stale subjects_framed gate)."""
    plan = SceneDirectorPlan(
        visual_objective="A distinctive V2 visual objective.",
        coverage_strategy=_V2_DEFAULT_COVERAGE_STRATEGY,
    )
    spec = _spec(
        shot_intent=_shot_intent(subjects_framed=()),  # empty -- the stale gate's failure case
        scene_director_plan=plan,
    )
    result = project_h3_execution_prompt(spec, prompt_profile=H3_OFFICIAL_NATIVE_REF2VA_V2)
    assert _V2_DEFAULT_COVERAGE_STRATEGY not in result.text, (
        "renderer must have excluded the default coverage_strategy phrase"
    )
    report = evaluate_h3_prompt_semantic_coverage(spec, result, workflow_role="CONTINUE")
    row = _row(report, "DIRECTOR_SCENE_PLAN")
    assert row.status == VerificationStatus.VERIFIED_DETERMINISTIC, row.detail


def test_v2_non_default_coverage_strategy_still_required() -> None:
    """Section 12 (negative case): a REAL, non-default coverage_strategy
    must still be required verbatim -- the exemption must not broaden
    beyond exactly the V2 default phrase."""
    plan = SceneDirectorPlan(
        visual_objective="A distinctive V2 visual objective, second case.",
        coverage_strategy="A specific, non-default coverage strategy unique to this test.",
    )
    spec = _spec(shot_intent=_shot_intent(subjects_framed=()), scene_director_plan=plan)
    result = project_h3_execution_prompt(spec, prompt_profile=H3_OFFICIAL_NATIVE_REF2VA_V2)
    assert plan.coverage_strategy in result.text
    report = evaluate_h3_prompt_semantic_coverage(spec, result, workflow_role="CONTINUE")
    row = _row(report, "DIRECTOR_SCENE_PLAN")
    assert row.status == VerificationStatus.VERIFIED_DETERMINISTIC, row.detail


def test_cleaned_to_empty_subfield_does_not_force_false_missing() -> None:
    """Section 5: a subfield whose ENTIRE content is a token
    _clean_model_facing_text removes (cleans to empty) must not be treated
    as a required-but-missing obligation -- the renderer would emit nothing
    for it either, so the checker must not require it."""
    plan = SceneDirectorPlan(
        visual_objective="A distinctive visual objective for the empty-subfield case.",
        shot_rhythm="event-9",  # cleans to "" entirely
    )
    spec = _spec(shot_intent=_shot_intent(), scene_director_plan=plan)
    result = project_h3_execution_prompt(spec, prompt_profile=H3_OFFICIAL_CLEAN_REF2VA_V1)
    assert _clean_model_facing_text(plan.shot_rhythm) == ""
    report = evaluate_h3_prompt_semantic_coverage(spec, result, workflow_role="CONTINUE")
    row = _row(report, "DIRECTOR_SCENE_PLAN")
    assert row.status == VerificationStatus.VERIFIED_DETERMINISTIC, row.detail
