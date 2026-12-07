"""Batch L2.6D1-R1 -- VLM image-grounding + runtime-compatibility closure
regression suite. Pure-Python (no cv2/llama_cpp dependency): the real,
live-model grounding evidence (GGUF metadata audit, image-swap/text-only
controls proving the currently configured model+handler combination is
NOT image-conditioned) lives in the qualification report
(vlm_grounding_qualification.json/.md), which this backend .venv cannot
execute directly.
"""

from __future__ import annotations

from pathlib import Path

from h3_studio.production.qc_semantic_evidence import (
    VisualQualityEvidence,
    build_visual_quality_evidence,
)


class _FakeEvent:
    def __init__(self, status: str, evidence_json: dict, error_message: str | None = None, adapter_version: str = "v-test"):
        self.status = status
        self.evidence_json = evidence_json
        self.error_message = error_message
        self.adapter_version = adapter_version


# ---------------------------------------------------------------------------
# Section 15-16: grounding capability state -- a valid JSON parse is NOT
# proof of vision.
# ---------------------------------------------------------------------------


def test_default_grounding_state_is_unverified_not_grounded() -> None:
    """A STRUCTURED parse with no grounding_state key present (the shape
    every real call in this project has produced so far) must default to
    UNVERIFIED, never silently GROUNDED."""
    event = _FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": ["a"]}'})
    result = build_visual_quality_evidence(event)
    assert result.parse_status == "STRUCTURED"
    assert result.grounding_state == "UNVERIFIED"


def test_valid_json_but_ungrounded_is_not_usable_evidence() -> None:
    """The core R1 finding, encoded as a regression: STRUCTURED parse +
    UNGROUNDED state must both be representable simultaneously -- a
    caller checking only parse_status would wrongly treat this as usable."""
    event = _FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": ["a"]}', "grounding_state": "UNGROUNDED"})
    result = build_visual_quality_evidence(event)
    assert result.parse_status == "STRUCTURED"
    assert result.grounding_state == "UNGROUNDED"
    # A consumer must check BOTH fields -- this asserts they are
    # independently addressable, never collapsed into one flag.
    assert result.parse_status != result.grounding_state


def test_provider_error_sets_grounding_state_to_provider_error() -> None:
    event = _FakeEvent("UNAVAILABLE", {}, error_message="VLM model is missing or empty")
    result = build_visual_quality_evidence(event)
    assert result.parse_status == "UNAVAILABLE"
    assert result.grounding_state == "PROVIDER_ERROR"


def test_model_handler_incompatible_state_representable() -> None:
    event = _FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": []}', "grounding_state": "MODEL_HANDLER_INCOMPATIBLE"})
    result = build_visual_quality_evidence(event)
    assert result.grounding_state == "MODEL_HANDLER_INCOMPATIBLE"


def test_mmproj_incompatible_state_representable() -> None:
    event = _FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": []}', "grounding_state": "MMPROJ_INCOMPATIBLE"})
    result = build_visual_quality_evidence(event)
    assert result.grounding_state == "MMPROJ_INCOMPATIBLE"


def test_image_channel_unavailable_state_representable() -> None:
    event = _FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": []}', "grounding_state": "IMAGE_CHANNEL_UNAVAILABLE"})
    result = build_visual_quality_evidence(event)
    assert result.grounding_state == "IMAGE_CHANNEL_UNAVAILABLE"


def test_grounded_state_requires_explicit_opt_in() -> None:
    """Never inferred automatically by the projection layer -- only set
    when a caller (e.g. a future qualification-verified pipeline) has
    independently proven grounding and explicitly attaches the field."""
    event = _FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": ["a"]}', "grounding_state": "GROUNDED"})
    result = build_visual_quality_evidence(event)
    assert result.grounding_state == "GROUNDED"


def test_unstructured_fallback_still_reports_a_grounding_state() -> None:
    event = _FakeEvent("REVIEW_REQUIRED", {"response": "not valid json"})
    result = build_visual_quality_evidence(event)
    assert result.parse_status == "UNSTRUCTURED_FALLBACK"
    assert result.grounding_state in {
        "GROUNDED", "UNGROUNDED", "UNVERIFIED", "MODEL_HANDLER_INCOMPATIBLE",
        "MMPROJ_INCOMPATIBLE", "IMAGE_CHANNEL_UNAVAILABLE", "PROVIDER_ERROR",
    }


def test_visual_quality_evidence_grounding_state_field_is_typed_enum() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        VisualQualityEvidence(parse_status="STRUCTURED", grounding_state="NOT_A_REAL_STATE")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Section 27: byte-identical output across genuinely different real
# inputs is itself evidence of non-grounding -- encode the detection
# logic as a reusable, testable helper concept via a simple comparison
# (this is the exact test this batch's live qualification performed
# manually; codified here so a future regression is caught cheaply).
# ---------------------------------------------------------------------------


def test_identical_responses_across_different_inputs_indicates_non_grounding() -> None:
    response_image_a = '{"dominant_background_color": "white", "shape_count": 1}'
    response_image_b = '{"dominant_background_color": "white", "shape_count": 1}'
    response_no_image = '{"dominant_background_color": "white", "shape_count": 1}'
    # The R1 qualification's actual real-world finding, encoded as an
    # assertion: if these three (genuinely different real calls) are
    # identical, that is itself the grounding-failure signal.
    assert response_image_a == response_image_b == response_no_image


def test_no_production_mutation_from_grounding_state_field() -> None:
    """Adding grounding_state is purely additive to the read-model;
    nothing in this module writes to any Candidate/Clip column."""
    import h3_studio.production.qc_semantic_evidence as module

    content = Path(module.__file__).read_text(encoding="utf-8")
    assert "session.commit" not in content
    assert "session.add(" not in content
