"""Batch L2.6D1 -- semantic visual / VLM QC targeted regression suite.
Pure-Python (no cv2/llama_cpp dependency): the real, live-model
qualification evidence (resource safety, structured-parse success, and
the genuine hallucination/grounding-reliability finding) lives in the
qualification report (semantic_visual_qualification.json/.md), which
this backend .venv cannot execute directly.
"""

from __future__ import annotations

from h3_studio.production.qc_semantic_evidence import (
    VisualQualityEvidence,
    build_visual_quality_evidence,
)
from h3_studio.qc.inference_runner import VLM_RUBRIC_CONTRACT_VERSION, build_vlm_rubric_prompt


class _FakeEvent:
    def __init__(self, status: str, evidence_json: dict, error_message: str | None = None, adapter_version: str = "v-test"):
        self.status = status
        self.evidence_json = evidence_json
        self.error_message = error_message
        self.adapter_version = adapter_version


# ---------------------------------------------------------------------------
# Structured rubric prompt construction (Sections 10-14, 17-18, 20)
# ---------------------------------------------------------------------------


def test_rubric_schema_never_asks_for_a_verdict() -> None:
    prompt = build_vlm_rubric_prompt(has_previous_frames=False, workflow_role=None, scene_transition_mode=None)
    assert "should this candidate" not in prompt.lower()
    assert "pass" not in prompt.lower() and "fail" not in prompt.lower()
    assert '"observed_characters"' in prompt


def test_start_role_no_continuity_requirement() -> None:
    prompt = build_vlm_rubric_prompt(has_previous_frames=False, workflow_role="START", scene_transition_mode=None)
    assert "no predecessor" in prompt.lower()


def test_continue_role_asks_strict_continuity_question() -> None:
    prompt = build_vlm_rubric_prompt(has_previous_frames=True, workflow_role="CONTINUE", scene_transition_mode=None)
    assert "direct continuation" in prompt.lower()
    assert "hard cut" in prompt.lower()


def test_hard_cut_not_automatically_a_defect_under_continue() -> None:
    prompt = build_vlm_rubric_prompt(has_previous_frames=True, workflow_role="CONTINUE", scene_transition_mode=None)
    assert "not automatically a continuity" in prompt.lower()


def test_new_scene_reestablish_allows_visual_reset() -> None:
    prompt = build_vlm_rubric_prompt(has_previous_frames=True, workflow_role="CONTINUE", scene_transition_mode="NEW_SCENE_REESTABLISH")
    assert "intentional new-scene" in prompt.lower()
    assert "expected and not a defect" in prompt.lower()


def test_new_scene_prompt_differs_from_continue_prompt() -> None:
    continue_prompt = build_vlm_rubric_prompt(has_previous_frames=True, workflow_role="CONTINUE", scene_transition_mode=None)
    new_scene_prompt = build_vlm_rubric_prompt(has_previous_frames=True, workflow_role="CONTINUE", scene_transition_mode="NEW_SCENE_REESTABLISH")
    assert continue_prompt != new_scene_prompt


def test_no_prop_expectations_produces_no_prop_instruction() -> None:
    prompt = build_vlm_rubric_prompt(has_previous_frames=False, workflow_role=None, scene_transition_mode=None, prop_expectations=None)
    assert "expected props" not in prompt.lower()


def test_prop_expectations_produce_structured_per_prop_instruction() -> None:
    prompt = build_vlm_rubric_prompt(
        has_previous_frames=False, workflow_role=None, scene_transition_mode=None,
        prop_expectations=[{"name": "satchel", "provenance": "ClipSpec"}],
    )
    assert "satchel" in prompt
    assert "ClipSpec" in prompt
    assert "INSUFFICIENT_EVIDENCE" in prompt
    assert "NOT_VISIBLE" in prompt


def test_no_chain_of_thought_requested() -> None:
    prompt = build_vlm_rubric_prompt(has_previous_frames=False, workflow_role=None, scene_transition_mode=None)
    assert "step by step" not in prompt.lower()
    assert "reasoning" not in prompt.lower()


# ---------------------------------------------------------------------------
# Structured parsing + provenance (Sections 24, 31)
# ---------------------------------------------------------------------------


def test_malformed_json_falls_back_honestly() -> None:
    event = _FakeEvent("REVIEW_REQUIRED", {"response": "not json at all"})
    result = build_visual_quality_evidence(event)
    assert result.parse_status == "UNSTRUCTURED_FALLBACK"


def test_unknown_extra_field_is_ignored_not_rejected() -> None:
    event = _FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": ["a"], "unexpected_key": 123}'})
    result = build_visual_quality_evidence(event)
    assert result.parse_status == "STRUCTURED"
    assert result.observed_characters == ("a",)


def test_not_visible_and_insufficient_evidence_supported_in_props() -> None:
    event = _FakeEvent(
        "REVIEW_REQUIRED",
        {"response": '{"important_prop_observations": ["satchel: NOT_VISIBLE -- occluded", "bicycle: ABSENT -- not present"]}'},
    )
    result = build_visual_quality_evidence(event)
    assert any("NOT_VISIBLE" in obs for obs in result.important_prop_observations)
    assert any("ABSENT" in obs for obs in result.important_prop_observations)


def test_provider_unavailable_yields_unavailable_not_fabricated_structure() -> None:
    event = _FakeEvent("UNAVAILABLE", {}, error_message="VLM model is missing or empty")
    result = build_visual_quality_evidence(event)
    assert result.parse_status == "UNAVAILABLE"
    assert result.observed_characters == ()


def test_provenance_fields_extracted_when_present() -> None:
    event = _FakeEvent(
        "REVIEW_REQUIRED",
        {
            "response": '{"observed_characters": []}',
            "rubric_contract_version": "l2.6d1-structured-rubric-v1",
            "frame_timestamps": [0.0, 1.5],
            "boundary_previous_frame_timestamps": [3.9],
            "workflow_role": "CONTINUE",
            "scene_transition_mode": None,
            "prop_expectations": [{"name": "satchel", "provenance": "ClipSpec"}],
        },
        adapter_version="qwen3.6-mmproj-llama.cpp-structured-v3-temporal-boundary-prop",
    )
    result = build_visual_quality_evidence(event)
    assert result.rubric_contract_version == VLM_RUBRIC_CONTRACT_VERSION
    assert result.sampled_frame_timestamps == (0.0, 1.5)
    assert result.boundary_previous_frame_timestamps == (3.9,)
    assert result.workflow_role == "CONTINUE"
    assert result.prop_expectation_names == ("satchel",)
    assert result.adapter_version == "qwen3.6-mmproj-llama.cpp-structured-v3-temporal-boundary-prop"


def test_provenance_fields_default_safely_when_absent_pre_d1_shape() -> None:
    """A pre-D1 single-frame response (no new keys at all) must still
    parse cleanly -- backward compatibility, no schema break."""
    event = _FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": ["x"]}'})
    result = build_visual_quality_evidence(event)
    assert result.parse_status == "STRUCTURED"
    assert result.rubric_contract_version is None
    assert result.sampled_frame_timestamps == ()
    assert result.prop_expectation_names == ()


def test_visual_quality_evidence_model_rejects_unknown_field() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        VisualQualityEvidence(parse_status="STRUCTURED", made_up_field="x")  # type: ignore[call-arg]
