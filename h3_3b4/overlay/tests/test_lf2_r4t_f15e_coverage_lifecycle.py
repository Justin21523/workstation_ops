from __future__ import annotations

from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.h3_prompt_semantic_coverage import (
    CoverageStage,
    evaluate_h3_prompt_semantic_coverage,
)
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import SpeakerBinding


def _spec() -> ClipSpec:
    return ClipSpec(
        purpose="hold the moment",
        story_intent="The quiet reaction changes the relationship.",
        style="cinematic",
        continuity="continue the same moment",
        camera="medium shot",
        actions="The subject watches the water.",
        audio="Harbor water and wind.",
        ending_state="The subject remains still.",
        bindings=(SpeakerBinding(speaker_key="a", subject_index=1, character_label="A", picture_slot_indexes=(1,), audio_slot_index=1),),
        present_subject_keys=("a",),
    )


def test_coverage_defaults_to_pre_bind_stage() -> None:
    spec = _spec()
    report = evaluate_h3_prompt_semantic_coverage(spec, project_h3_execution_prompt(spec))

    assert report.coverage_stage is CoverageStage.PRE_BIND
    assert report.semantic_dump()["coverage_stage"] == "PRE_BIND_COVERAGE"


def test_coverage_can_be_explicitly_marked_final_submission_stage() -> None:
    spec = _spec()
    report = evaluate_h3_prompt_semantic_coverage(
        spec,
        project_h3_execution_prompt(spec),
        coverage_stage=CoverageStage.FINAL_SUBMISSION,
        speaker_voice_authority={"schema_version": "r4s-v1", "valid": True},
        reference_authority={"schema_version": "r4t-f4-v1", "valid": True},
    )

    assert report.coverage_stage is CoverageStage.FINAL_SUBMISSION
    assert report.semantic_dump()["coverage_stage"] == "FINAL_SUBMISSION_COVERAGE"
