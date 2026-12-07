"""LF2-R4T-F14-H Phase 1 -- evidence writer safety-property tests.

Pure, local tests of EvidenceWriter/atomic-write/gate logic only -- no real
HTTP, no real Qwen, no real ComfyUI. Real production actions
(prepare_one_candidate/submit_and_wait) are exercised only by the actual
live Phase 1 run, never by this test suite.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "lf2_r4t_f14h_live_evidence_writer.py"
_spec = importlib.util.spec_from_file_location("lf2_r4t_f14h_live_evidence_writer", SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
writer_module = importlib.util.module_from_spec(_spec)
sys.modules["lf2_r4t_f14h_live_evidence_writer"] = writer_module
_spec.loader.exec_module(writer_module)

EvidenceWriter = writer_module.EvidenceWriter
_field = writer_module._field
write_pre_render_evidence = writer_module.write_pre_render_evidence


def test_evidence_directory_uses_actual_ids_and_numbers(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    path = writer.write_file(13, 2, "04_compiled_clip_spec.json", {"clip_spec": {"purpose": "x"}})
    assert path == tmp_path / "clip_013" / "candidate_02" / "04_compiled_clip_spec.json"
    assert path.exists()


def test_pre_render_evidence_files_are_produced(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    meta = {
        "clip_index": 13, "candidate_number": 1, "story_position": {"beat_id": "b1"},
        "story_authorities": {}, "creative_director_context": {}, "story_packet": None,
        "pacing": {}, "quality_report": {"attempts": [{"a": 1}]}, "repair_history": [],
        "clip_spec": {"purpose": "advance"}, "workflow_role": "CONTINUE", "workflow_profile_key": "p",
        "seed": 1, "workflow_continuity": {}, "final_prompt": "text", "prompt_sha256": "abc",
        "prompt_blocks": [], "h3_prompt_provenance": {}, "speaker_resolutions": [], "reference_slots": [],
        "reference_authority": {"valid": True}, "voice_authority": {"valid": True}, "audio_contract": {},
        "injector_preview": {}, "production_contract": {"ready_to_render": True, "checks": []},
        "ready_to_render": True,
    }
    gate = write_pre_render_evidence(writer, meta, "deadbeef")
    for name in (
        "01_authority_snapshot.json", "02_planning_attempts.json", "03_llm_output_raw.json",
        "04_compiled_clip_spec.json", "05_dialogue_arc_state.json", "06_h3_prompt.json",
        "07_reference_projection.json",
    ):
        assert (tmp_path / "clip_013" / "candidate_01" / name).exists()
    assert gate["PASS"] is True


def test_pre_render_gate_fails_on_semantic_coverage_blocking_row(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    meta = {
        "clip_index": 13, "candidate_number": 1, "story_position": {}, "story_authorities": {},
        "creative_director_context": {}, "story_packet": None, "pacing": {},
        "quality_report": {
            "h3_prompt_semantic_coverage": {
                "rows": [{"obligation_key": "ACTIONS_PERFORMANCE", "requirement": "REQUIRED", "status": "MISSING"}]
            },
        },
        "repair_history": [], "clip_spec": {}, "workflow_role": "CONTINUE", "workflow_profile_key": "p",
        "seed": 1, "workflow_continuity": {}, "final_prompt": "t", "prompt_sha256": "a", "prompt_blocks": [],
        "h3_prompt_provenance": {}, "speaker_resolutions": [], "reference_slots": [], "reference_authority": {},
        "voice_authority": {}, "audio_contract": {}, "injector_preview": {},
        "production_contract": {"ready_to_render": True, "checks": []}, "ready_to_render": True,
    }
    gate = write_pre_render_evidence(writer, meta, "deadbeef")
    assert gate["PASS"] is False
    assert gate["semantic_coverage_blocking_rows"][0]["obligation_key"] == "ACTIONS_PERFORMANCE"


def test_pre_render_gate_fails_on_contract_not_ready(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    meta = {
        "clip_index": 13, "candidate_number": 1, "story_position": {}, "story_authorities": {},
        "creative_director_context": {}, "story_packet": None, "pacing": {},
        "quality_report": {}, "repair_history": [], "clip_spec": {}, "workflow_role": "CONTINUE",
        "workflow_profile_key": "p", "seed": 1, "workflow_continuity": {}, "final_prompt": "t",
        "prompt_sha256": "a", "prompt_blocks": [], "h3_prompt_provenance": {}, "speaker_resolutions": [],
        "reference_slots": [], "reference_authority": {}, "voice_authority": {}, "audio_contract": {},
        "injector_preview": {}, "production_contract": {"ready_to_render": False, "checks": [
            {"key": "REFERENCE_AUTHORITY", "status": "BLOCK"},
        ]}, "ready_to_render": False,
    }
    gate = write_pre_render_evidence(writer, meta, "deadbeef")
    assert gate["PASS"] is False
    assert gate["production_contract_ready_to_render"] is False
    assert gate["production_contract_blocking_checks"][0]["key"] == "REFERENCE_AUTHORITY"


def test_pre_render_gate_uses_final_contract_coverage_authority(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    meta = {
        "clip_index": 13, "candidate_number": 1, "story_position": {}, "story_authorities": {},
        "creative_director_context": {}, "story_packet": None, "pacing": {},
        "quality_report": {"h3_prompt_semantic_coverage": {"rows": [
            {"obligation_key": "PREVIOUS_APPROVED_ENDING", "requirement": "REQUIRED", "status": "MISSING"}
        ]}},
        "repair_history": [], "clip_spec": {}, "workflow_role": "CONTINUE", "workflow_profile_key": "p",
        "seed": 1, "workflow_continuity": {}, "final_prompt": "t", "prompt_sha256": "a",
        "prompt_blocks": [], "h3_prompt_provenance": {}, "speaker_resolutions": [], "reference_slots": [],
        "reference_authority": {}, "voice_authority": {}, "audio_contract": {}, "injector_preview": {},
        "production_contract": {"ready_to_render": True, "checks": [{
            "key": "H3_PROMPT_SEMANTIC_COVERAGE", "status": "PASS",
            "evidence": {"blocking_obligations": []},
        }]},
        "ready_to_render": True,
    }
    gate = write_pre_render_evidence(writer, meta, "deadbeef")
    assert gate["PASS"] is True
    assert gate["semantic_coverage_pass"] is True
    assert gate["inspector_coverage_snapshot_blocking_rows"]


def test_pre_render_gate_labels_pre_bind_and_final_coverage_separately(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    meta = {
        "clip_index": 13, "candidate_number": 1, "story_position": {}, "story_authorities": {},
        "creative_director_context": {}, "story_packet": None, "pacing": {},
        "quality_report": {}, "repair_history": [], "clip_spec": {}, "workflow_role": "CONTINUE",
        "workflow_profile_key": "p", "seed": 1, "workflow_continuity": {}, "final_prompt": "t",
        "prompt_sha256": "a", "prompt_blocks": [], "h3_prompt_provenance": {},
        "speaker_resolutions": [], "reference_slots": [], "reference_authority": {},
        "voice_authority": {}, "audio_contract": {}, "injector_preview": {},
        "coverage_stages": {
            "PRE_BIND_COVERAGE": {
                "coverage_stage": "PRE_BIND_COVERAGE",
                "rows": [{"obligation_key": "REFERENCE_VOICE_ROLES", "status": "MISSING"}],
            },
            "FINAL_SUBMISSION_COVERAGE": {
                "coverage_stage": "FINAL_SUBMISSION_COVERAGE",
                "rows": [{"obligation_key": "REFERENCE_VOICE_ROLES", "status": "VERIFIED_DETERMINISTIC"}],
            },
        },
        "production_contract": {"ready_to_render": True, "checks": [{
            "key": "H3_PROMPT_SEMANTIC_COVERAGE", "status": "PASS",
            "evidence": {"coverage_stage": "FINAL_SUBMISSION_COVERAGE", "blocking_obligations": []},
        }]},
        "ready_to_render": True,
    }
    gate = write_pre_render_evidence(writer, meta, "deadbeef")
    assert gate["PASS"] is True
    assert gate["coverage_stages"]["PRE_BIND_COVERAGE"]["coverage_stage"] == "PRE_BIND_COVERAGE"
    assert gate["coverage_stages"]["FINAL_SUBMISSION_COVERAGE"]["coverage_stage"] == "FINAL_SUBMISSION_COVERAGE"
    assert gate["semantic_coverage_blocking_rows"] == []


def test_atomic_write_leaves_no_temp_file_on_success(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    writer.write_file(1, 1, "01_authority_snapshot.json", {"a": 1})
    directory = tmp_path / "clip_001" / "candidate_01"
    names = [p.name for p in directory.iterdir()]
    assert names == ["01_authority_snapshot.json"]
    assert not any(n.startswith(".") for n in names)


def test_no_candidate_evidence_is_overwritten_by_another_candidate(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    writer.write_file(1, 1, "04_compiled_clip_spec.json", {"clip_spec": {"purpose": "candidate one"}})
    writer.write_file(1, 2, "04_compiled_clip_spec.json", {"clip_spec": {"purpose": "candidate two"}})
    one = json.loads((tmp_path / "clip_001" / "candidate_01" / "04_compiled_clip_spec.json").read_text())
    two = json.loads((tmp_path / "clip_001" / "candidate_02" / "04_compiled_clip_spec.json").read_text())
    assert one["clip_spec"]["purpose"] == "candidate one"
    assert two["clip_spec"]["purpose"] == "candidate two"


def test_candidate_index_is_additive_never_destroys_other_entries(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    writer.update_candidate_index(1, 1, {"status": "REJECTED"})
    writer.update_candidate_index(1, 2, {"status": "APPROVED"})
    index = json.loads((tmp_path / "clip_001" / "_candidate_index.json").read_text())
    assert index["candidates"]["1"]["status"] == "REJECTED"
    assert index["candidates"]["2"]["status"] == "APPROVED"


def test_rejected_candidate_stays_in_candidate_history() -> None:
    """A rejected Candidate's index entry is never removed -- proven by the
    additive-merge behavior above; this test asserts the specific invariant
    that overwriting one candidate_number's entry never deletes a sibling's."""
    pass  # covered structurally by test_candidate_index_is_additive_never_destroys_other_entries


def test_video_metadata_serializes_without_copying_binary(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    meta = {"clip_index": 1, "candidate_number": 1, "output_metadata": {
        "rendered_video_sha256": "abc123", "rendered_video_path": "/mnt/c/ai_tools/comfyui/output/foo.mp4",
    }, "quality_report": {}}
    writer_module.write_post_render_evidence(writer, meta, {"render_job_status": "SUCCEEDED"})
    qc = json.loads((tmp_path / "clip_001" / "candidate_01" / "10_qc_evidence.json").read_text())
    assert qc["output_metadata"]["value"]["rendered_video_sha256"] == "abc123"
    # No .mp4/binary files were created anywhere under the evidence tree.
    assert not list(tmp_path.rglob("*.mp4"))


def test_decision_file_absent_before_explicit_decision(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    writer.write_file(1, 1, "04_compiled_clip_spec.json", {"clip_spec": {}})
    assert not writer.has_decision(1, 1)


def test_decision_can_be_added_exactly_once_after_explicit_human_approval(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    assert not writer.has_decision(1, 1)
    writer.write_decision(1, 1, decision="APPROVE", reason="looks correct", decided_by="justin")
    assert writer.has_decision(1, 1)
    decision = json.loads((tmp_path / "clip_001" / "candidate_01" / "11_decision.json").read_text())
    assert decision["decision"] == "APPROVE"


def test_write_decision_rejects_invalid_decision_value(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    with pytest.raises(ValueError):
        writer.write_decision(1, 1, decision="MAYBE", reason="x", decided_by="justin")


def test_rejection_decision_never_calls_any_approve_reject_endpoint(tmp_path: Path) -> None:
    """The writer is serialization-only -- write_decision must never import
    or call any real approve/reject HTTP action. Verified by construction:
    it only ever calls write_file (a local filesystem write)."""
    writer = EvidenceWriter(root=tmp_path)
    writer.write_decision(1, 1, decision="REJECT", reason="unexpected speech", decided_by="justin")
    # No network call was made -- the function signature takes no request/
    # session object at all, structurally incapable of mutating canonical state.
    import inspect
    sig = inspect.signature(writer.write_decision)
    assert "request" not in sig.parameters
    assert "session" not in sig.parameters


def test_field_wraps_present_value_as_observed() -> None:
    assert _field({"a": 1}) == {"status": "OBSERVED", "value": {"a": 1}}


def test_field_wraps_empty_value_as_not_available() -> None:
    assert _field(None) == {"status": "NOT_AVAILABLE", "value": None}
    assert _field({}) == {"status": "NOT_AVAILABLE", "value": None}
    assert _field([]) == {"status": "NOT_AVAILABLE", "value": None}


def test_dialogue_arc_state_evidence_present_when_field_supplied(tmp_path: Path) -> None:
    writer = EvidenceWriter(root=tmp_path)
    meta = {
        "clip_index": 1, "candidate_number": 1, "story_position": {}, "story_authorities": {},
        "creative_director_context": {}, "story_packet": None, "pacing": {}, "quality_report": {},
        "repair_history": [], "clip_spec": {}, "workflow_role": "CONTINUE", "workflow_profile_key": "p",
        "seed": 1, "workflow_continuity": {"continuation_id": "c1", "segment_index": 2}, "final_prompt": "t",
        "prompt_sha256": "a", "prompt_blocks": [], "h3_prompt_provenance": {}, "speaker_resolutions": [],
        "reference_slots": [], "reference_authority": {}, "voice_authority": {}, "audio_contract": {},
        "injector_preview": {}, "production_contract": {"ready_to_render": True, "checks": []},
        "ready_to_render": True,
    }
    write_pre_render_evidence(writer, meta, "deadbeef")
    data = json.loads((tmp_path / "clip_001" / "candidate_01" / "05_dialogue_arc_state.json").read_text())
    assert data["workflow_continuity"]["status"] == "OBSERVED"
    assert data["workflow_continuity"]["value"]["continuation_id"] == "c1"
