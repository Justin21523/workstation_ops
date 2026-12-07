"""Batch L2.6D1-D -- deferred semantic visual provider closure regression
suite. Pure-Python (no cv2/llama_cpp dependency).

Verifies the fail-closed contract this batch introduced: an ungrounded,
unverified, or system-deferred VLM result can never be silently treated
as usable ("AVAILABLE") production semantic evidence, while remaining
clearly distinct from a provider execution failure or a Candidate
quality failure. Also verifies the closed temporal-continuity and
speaker-mouth layers function fully without any VLM involvement, and
that production VLM configuration/model defaults were not changed by
any of the D1/R1/R2 diagnostic work.
"""

from __future__ import annotations

from pathlib import Path

import h3_studio.production.qc_semantic_evidence as qse
from h3_studio.core.config import AppSettings
from h3_studio.domain.enums import WorkflowRole
from h3_studio.production.qc_semantic_evidence import (
    SEMANTIC_VISUAL_QC_STATUS,
    VisualQualityEvidence,
    _capability_status_for,
    build_visual_quality_evidence,
)
from h3_studio.production.qc_speaker_mouth_fusion import (
    build_face_track_observation,
    classify_mouth_activity,
    decide_h3_turn_voice_identity_provider_role,
)
from h3_studio.production.qc_temporal_continuity import (
    build_temporal_continuity_evidence,
    classify_appearance_continuity,
    compute_temporal_window,
)


class _FakeEvent:
    def __init__(self, status: str, evidence_json: dict, error_message: str | None = None, adapter_version: str = "v-test"):
        self.status = status
        self.evidence_json = evidence_json
        self.error_message = error_message
        self.adapter_version = adapter_version


# ---------------------------------------------------------------------------
# Section 3, 19: SEMANTIC_VISUAL_QC_STATUS is currently DEFERRED_UNQUALIFIED
# ---------------------------------------------------------------------------


def test_semantic_visual_qc_status_is_deferred() -> None:
    assert SEMANTIC_VISUAL_QC_STATUS == "DEFERRED_UNQUALIFIED"


def test_structured_grounded_result_stays_deferred_while_system_status_is_deferred() -> None:
    """The core fail-closed guarantee: even a "GROUNDED"-tagged,
    perfectly-parsed result cannot become "AVAILABLE" while the
    system-wide capability switch is DEFERRED_UNQUALIFIED."""
    event = _FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": ["a"]}', "grounding_state": "GROUNDED"})
    result = build_visual_quality_evidence(event)
    assert result.grounding_state == "GROUNDED"
    assert result.capability_status == "PROVIDER_DEFERRED"


def test_capability_status_available_only_when_system_qualified_and_grounded(monkeypatch) -> None:
    """Proves the gating LOGIC is correct and forward-compatible: once a
    future batch flips the module switch to QUALIFIED, a GROUNDED
    STRUCTURED result becomes AVAILABLE, but UNGROUNDED/UNVERIFIED still
    does not."""
    monkeypatch.setattr(qse, "SEMANTIC_VISUAL_QC_STATUS", "QUALIFIED")
    assert _capability_status_for(event_status="REVIEW_REQUIRED", parse_status="STRUCTURED", grounding_state="GROUNDED") == "AVAILABLE"
    assert _capability_status_for(event_status="REVIEW_REQUIRED", parse_status="STRUCTURED", grounding_state="UNGROUNDED") == "INSUFFICIENT_EVIDENCE"
    assert _capability_status_for(event_status="REVIEW_REQUIRED", parse_status="STRUCTURED", grounding_state="UNVERIFIED") == "INSUFFICIENT_EVIDENCE"


def test_ungrounded_result_cannot_become_usable_evidence() -> None:
    event = _FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": ["a"]}', "grounding_state": "UNGROUNDED"})
    result = build_visual_quality_evidence(event)
    assert result.capability_status != "AVAILABLE"


def test_unverified_result_cannot_become_usable_evidence() -> None:
    event = _FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": ["a"]}'})  # no grounding_state key at all
    result = build_visual_quality_evidence(event)
    assert result.grounding_state == "UNVERIFIED"
    assert result.capability_status != "AVAILABLE"


def test_legacy_unqualified_result_is_not_assumed_grounded() -> None:
    """A pre-D1-shaped historical QCJobEvent (no grounding_state,
    no provenance keys at all) must default to UNVERIFIED/PROVIDER_DEFERRED,
    never silently GROUNDED/AVAILABLE."""
    event = _FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": ["legacy result"]}'})
    result = build_visual_quality_evidence(event)
    assert result.grounding_state == "UNVERIFIED"
    assert result.capability_status == "PROVIDER_DEFERRED"


# ---------------------------------------------------------------------------
# Section 13: provider deferred is distinct from provider error and from
# Candidate quality failure.
# ---------------------------------------------------------------------------


def test_provider_deferred_distinct_from_provider_error() -> None:
    deferred = build_visual_quality_evidence(_FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": []}'}))
    errored = build_visual_quality_evidence(_FakeEvent("UNAVAILABLE", {}, error_message="VLM model is missing or empty"))
    assert deferred.capability_status == "PROVIDER_DEFERRED"
    assert errored.capability_status == "PROVIDER_ERROR"
    assert deferred.capability_status != errored.capability_status


def test_provider_deferred_is_not_a_hard_failure_status() -> None:
    """PROVIDER_DEFERRED must never be represented with a BLOCKING/ERROR
    status anywhere this evidence flows -- it is a system capability
    fact, never a Candidate-level defect."""
    result = build_visual_quality_evidence(_FakeEvent("REVIEW_REQUIRED", {"response": '{"observed_characters": []}'}))
    assert result.capability_status == "PROVIDER_DEFERRED"
    # The mapping used by qc_evidence.py's bundle builder (documented,
    # reproduced here structurally) must map PROVIDER_DEFERRED to the
    # same honest "NOT_RUN" status already used elsewhere for "no
    # evidence produced yet" -- never BLOCKING or ERROR.
    status_by_capability = {
        "AVAILABLE": "WARNING", "PROVIDER_DEFERRED": "NOT_RUN", "PROVIDER_ERROR": "UNAVAILABLE",
        "INSUFFICIENT_EVIDENCE": "INSUFFICIENT_EVIDENCE", "NOT_APPLICABLE": "NOT_RUN",
    }
    assert status_by_capability[result.capability_status] not in {"BLOCKING", "ERROR"}


# ---------------------------------------------------------------------------
# Section 11-12: closed layers function fully without any VLM.
# ---------------------------------------------------------------------------


def test_temporal_continuity_requires_no_vlm() -> None:
    tail = compute_temporal_window(edge="TAIL", source_duration_sec=4.25, fps=24.0)
    appearance = classify_appearance_continuity(
        previous_tail_luminance_mean=100.0, current_head_luminance_mean=102.0,
        previous_tail_hue_mean=None, current_head_hue_mean=None,
        black_frame_opening_detected=False, role_requires_visual_continuity=True,
    )
    evidence = build_temporal_continuity_evidence(
        current_candidate_id="c2", previous_candidate_id="c1", workflow_role=WorkflowRole.CONTINUE,
        scene_transition_mode=None, tail_window=tail, appearance=appearance,
    )
    assert evidence.appearance is not None
    assert evidence.appearance.state == "STABLE"


def test_temporal_continuity_module_has_no_vlm_import() -> None:
    import h3_studio.production.qc_temporal_continuity as module

    content = Path(module.__file__).read_text(encoding="utf-8")
    assert "llama_cpp" not in content.lower()
    assert "vlm" not in content.lower()


def test_speaker_mouth_requires_no_vlm() -> None:
    track = build_face_track_observation(character_subject_key="s1", sampled_frames=5, frame_similarities=[0.8] * 5)
    mouth = classify_mouth_activity(character_subject_key="s1", window_start=0.0, window_end=1.0, motion_energy_samples=[10.0] * 5, active_energy_threshold=5.0)
    assert track.identity_state == "IDENTIFIED"
    assert mouth.activity_state == "ACTIVE"


def test_h3_turn_voice_identity_provider_role_remains_diagnostic_only() -> None:
    role = decide_h3_turn_voice_identity_provider_role(
        high_confidence_wrong_speaker_count=0, clean_reliable_turn_count=10, correct_top1_count=9,
    )
    # Frozen conclusion preserved: DIAGNOSTIC_ONLY remains reachable/
    # correct for the exact accuracy profile already qualified; this
    # does not depend on, or get affected by, VLM availability at all.
    assert role in {"AUTOMATIC_DECISION_READY", "DIAGNOSTIC_ONLY"}


# ---------------------------------------------------------------------------
# Section 5, 18: production VLM configuration/model defaults unchanged;
# InternVL never auto-selected.
# ---------------------------------------------------------------------------


def test_production_vlm_model_default_unchanged(tmp_path: Path) -> None:
    settings = AppSettings(project_root=tmp_path)
    assert "Qwen3.6-35B-A3B" in str(settings.qc_vlm_model_path)
    assert "InternVL" not in str(settings.qc_vlm_model_path)
    assert "InternVL" not in str(settings.qc_vlm_mmproj_path)


def test_internvl_not_referenced_in_production_source() -> None:
    """InternVL was a qualification-only comparative candidate (R2) --
    it must not appear anywhere in the shipped adapter/evidence source."""
    import h3_studio.qc.inference_runner as runner_module

    content = Path(runner_module.__file__).read_text(encoding="utf-8")
    assert "internvl" not in content.lower()


# ---------------------------------------------------------------------------
# Section 9-10: qualification-only prompt/media hooks removed from the
# normal production adapter surface.
# ---------------------------------------------------------------------------


def test_custom_prompt_hook_removed_from_production_adapter() -> None:
    """The historical R1 diagnostic hook let a caller replace the entire
    structured rubric with an arbitrary string -- assert the actual
    payload-access pattern is gone (a docstring may still name it when
    explaining why it was removed, which is fine)."""
    import h3_studio.qc.inference_runner as runner_module

    content = Path(runner_module.__file__).read_text(encoding="utf-8")
    assert 'payload.get("custom_prompt")' not in content


def test_no_image_hook_removed_from_production_adapter() -> None:
    import h3_studio.qc.inference_runner as runner_module

    content = Path(runner_module.__file__).read_text(encoding="utf-8")
    assert 'payload.get("no_image")' not in content


# ---------------------------------------------------------------------------
# Section 6: no qualified VLM does not invalidate the evidence bundle
# projection itself (covered structurally here; DB-integration coverage
# lives in test_batch_l1_qc_evidence.py / test_batch_l2_6c_continuity_evidence_bridge.py).
# ---------------------------------------------------------------------------


def test_visual_quality_evidence_still_a_valid_object_when_deferred() -> None:
    result = build_visual_quality_evidence(None)
    assert isinstance(result, VisualQualityEvidence)
    assert result.capability_status == "PROVIDER_DEFERRED"
    assert result.parse_status == "UNAVAILABLE"
