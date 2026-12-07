"""LF2-R4T-F13 section O: evaluator honesty. A configured checkpoint path
must never read as PASS, and a proxy must never read as real model
inference -- every quality component carries an explicit evaluator_type."""

from __future__ import annotations

from h3_studio.production.post_render_quality import candidate_quality_report


def test_proxy_and_real_model_components_are_labeled_distinctly() -> None:
    report = candidate_quality_report(
        candidate_id="c1",
        components={
            "media": {"status": "PASS"},
            "visual_continuity": {"status": "PASS"},
            "visual_continuity_flow": {"status": "PASS_WITH_WARNING"},
            "speech_adherence": {"status": "PASS", "classification": "NO_SPEECH"},
            "lip_sync": {"status": "REVIEW_REQUIRED"},
            "face_identity": {"status": "NOT_EVALUATED"},
        },
    )
    components = report["components"]
    assert components["media"]["evaluator_type"] == "DETERMINISTIC"
    # "visual_continuity" is the deterministic previous/current-Clip boundary
    # luminance proxy; the real RAFT intra-Clip flow evidence is a distinct
    # component so it never silently overwrites the deterministic one.
    assert components["visual_continuity"]["evaluator_type"] == "PROXY"
    assert components["visual_continuity_flow"]["evaluator_type"] == "REAL_MODEL"
    assert components["speech_adherence"]["evaluator_type"] == "REAL_MODEL"
    assert components["lip_sync"]["evaluator_type"] == "HUMAN_REQUIRED"
    assert components["face_identity"]["evaluator_type"] == "REAL_MODEL"


def test_unknown_component_defaults_to_not_evaluated() -> None:
    report = candidate_quality_report(
        candidate_id="c1", components={"some_future_adapter": {"status": "PASS"}}
    )
    assert report["components"]["some_future_adapter"]["evaluator_type"] == "NOT_EVALUATED"


def test_explicit_evaluator_type_is_never_overridden() -> None:
    report = candidate_quality_report(
        candidate_id="c1",
        components={"media": {"status": "PASS", "evaluator_type": "HEURISTIC"}},
    )
    assert report["components"]["media"]["evaluator_type"] == "HEURISTIC"
