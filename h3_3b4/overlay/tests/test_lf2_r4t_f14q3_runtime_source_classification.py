"""LF2-R4T-F14-Q3 sec.6/10 -- runtime source classification.

An approved Candidate's duration evidence is either real render metadata
(populated by the H3/ComfyUI pipeline once a video artifact exists) or the
pre-render workflow-geometry estimate. ``resolve_candidate_runtime_source``
never guesses -- it reports exactly which one is present, and is evidence
only: it does not change the existing, already-validated geometry-based
Episode/Beat runtime aggregation formula.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from h3_studio.story.runtime_budget import resolve_candidate_runtime_source


@dataclass
class _FakeCandidate:
    output_metadata_json: dict[str, Any] = field(default_factory=dict)


def test_no_metadata_is_profile_geometry_fallback() -> None:
    assert resolve_candidate_runtime_source(_FakeCandidate({})) == "PROFILE_GEOMETRY_FALLBACK"


def test_media_duration_sec_top_level_is_actual_render_metadata() -> None:
    candidate = _FakeCandidate({"media_duration_sec": 4.25})
    assert resolve_candidate_runtime_source(candidate) == "ACTUAL_RENDER_METADATA"


def test_video_artifact_metadata_duration_sec_is_actual_render_metadata() -> None:
    candidate = _FakeCandidate({"video_artifact": {"metadata": {"duration_sec": 4.25}}})
    assert resolve_candidate_runtime_source(candidate) == "ACTUAL_RENDER_METADATA"


def test_zero_or_negative_duration_is_not_treated_as_actual() -> None:
    assert resolve_candidate_runtime_source(_FakeCandidate({"media_duration_sec": 0})) == "PROFILE_GEOMETRY_FALLBACK"
    assert resolve_candidate_runtime_source(_FakeCandidate({"media_duration_sec": -1})) == "PROFILE_GEOMETRY_FALLBACK"


def test_non_dict_metadata_is_profile_geometry_fallback() -> None:
    candidate = _FakeCandidate()
    candidate.output_metadata_json = None  # type: ignore[assignment]
    assert resolve_candidate_runtime_source(candidate) == "PROFILE_GEOMETRY_FALLBACK"


def test_missing_metadata_attribute_is_profile_geometry_fallback() -> None:
    class _NoMetadata:
        pass

    assert resolve_candidate_runtime_source(_NoMetadata()) == "PROFILE_GEOMETRY_FALLBACK"
