"""PR-5B-R6 -- New Scene Semantic Parity Closure Tests.

Verifies:
1. Contract server-side recompile parity under NEW_SCENE_REESTABLISH:
   - When scene_transition_authority == NEW_SCENE_REESTABLISH, recompile sets previous_approved_ending=None.
   - Parity check passes without SHADOW_ORIGIN false positive.
   - When scene_transition_authority == SAME_SCENE_CONTINUATION, previous_approved_ending is preserved.
   - Tampered ending under NEW_SCENE_REESTABLISH fails closed with SHADOW_ORIGIN.
   - Drift without authority fails closed with SHADOW_ORIGIN.
   - Prompt body tampering is strictly rejected with SHADOW_ORIGIN.
2. Episode assembly lineage validation:
   - Clip 1 START, previous_clip_index=None -> PASS.
   - Clip 2+ CONTINUE SAME_SCENE_CONTINUATION, previous_clip_index=clip-1 -> PASS.
   - Clip 2+ START NEW_SCENE_REESTABLISH, previous_clip_index=None -> PASS.
   - Clip 2+ START without NEW_SCENE_REESTABLISH -> FAIL closed.
   - Clip 2+ START with NEW_SCENE_REESTABLISH and previous_clip_index!=None -> FAIL closed.
   - Clip 2+ CONTINUE with NEW_SCENE_REESTABLISH -> FAIL closed.
   - Clip 2+ CONTINUE with wrong previous_clip_index -> FAIL closed.
   - Clip 2+ CONTINUE with missing previous_clip_index -> FAIL closed.
   - Clip 2+ missing workflow_mode metadata -> FAIL closed.
3. Multi-scene end-to-end dry assembly validation:
   - Scene 1 (Clips 1-3) -> Scene 2 (Clip 4 with START + NEW_SCENE_REESTABLISH) passes cleanly.
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from types import SimpleNamespace

from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production import episode_assembly
from h3_studio.production.contract import evaluate_production_contract, text_sha256
from h3_studio.production.episode_assembly import validate_episode
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding

A = SpeakerBinding(
    speaker_key="a",
    subject_index=1,
    character_label="Character A",
    picture_slot_indexes=(1,),
    audio_slot_index=1,
)


def _spec() -> ClipSpec:
    return ClipSpec(
        purpose="advance the plan",
        story_intent="Continue the scene.",
        style="cinematic, late golden hour",
        continuity="continue the same authorized visual moment",
        camera="medium shot, minimal drift",
        actions="The subject holds their position.",
        audio="Harbor water and a soft sea breeze.",
        ending_state="The scene holds.",
        bindings=(A,),
        present_subject_keys=("a",),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Ready."),),
    )


_REFERENCE_OK = {
    "schema_version": "r4f-v1",
    "valid": True,
    "errors": [],
    "picture_bindings": [],
    "audio_bindings": [],
}
_VOICE_OK = {
    "schema_version": "r4s-v1",
    "valid": True,
    "required_primary_voice_references": 1,
    "bindings": [],
}


def _contract_kwargs(*, execution_result, final_prompt: str, story_authority: dict, actual_ending: dict | None = None) -> dict:
    quality = {
        "passed": True,
        "stages": {"CLIP_PURPOSE": {"status": "PASS", "issues": []}},
        "h3_execution_prompt": execution_result.model_dump(mode="json"),
        "h3_execution_prompt_sha256": execution_result.sha256,
        "speaker_audio_tags": {"a": "<Audio 1>"},
        "speech_requirement": "OPTIONAL",
        "effective_new_footage_sec": None,
        "continuation_prompt_timeline": None,
    }
    return {
        "scope": {
            "project_id": "p",
            "episode_id": "e",
            "act_id": "a",
            "scene_id": "s",
            "beat_id": "b",
            "clip_id": "c",
            "workflow_role": "START",
        },
        "story_authority": story_authority,
        "pacing_authority": {"status": "PASS"},
        "runtime_budget": {
            "status": "PASS",
            "runtime_geometry": {"effective_new_duration_sec": 5.0, "fps": 24, "output_frames": 120},
        },
        "previous_canonical_authority": {},
        "actual_ending_authority": actual_ending or {},
        "environment_authority": {},
        "reference_authority": _REFERENCE_OK,
        "speaker_voice_authority": _VOICE_OK,
        "speech_contract": {"mode": "DIALOGUE"},
        "clip_spec": _spec().model_dump(mode="json"),
        "prompt_master": {"sha256": text_sha256(final_prompt), "execution_sha256": text_sha256(final_prompt)},
        "runtime_workflow": {
            "profile": "p1",
            "prompt_sha256": text_sha256(final_prompt),
            "injection_valid": True,
        },
        "final_prompt": final_prompt,
        "output_authority": {"candidate_namespace": "candidates/1", "latent_namespace": "latents/1"},
        "quality_gate": quality,
        "strict_evidence": True,
        "selected_references": (),
    }


# ==============================================================================
# 1. CONTRACT SERVER-SIDE RECOMPILATION TESTS (5 tests)
# ==============================================================================


def test_contract_recompile_new_scene_reestablish_clears_previous_ending() -> None:
    """1. NEW_SCENE_REESTABLISH with story_authority ending does NOT include
    previous approved ending in recompile, producing valid match without SHADOW_ORIGIN."""
    spec = _spec()
    # Real candidate generation for NEW_SCENE_REESTABLISH omits previous_approved_ending
    candidate_result = project_h3_execution_prompt(
        spec,
        speaker_audio_tags={"a": "<Audio 1>"},
        previous_approved_ending=None,
    )
    story_auth = {
        "valid": True,
        "act_id": "a",
        "scene_id": "s2",
        "beat_id": "b1",
        "scene_transition_authority": "NEW_SCENE_REESTABLISH",
    }
    actual_ending = {
        "status": "AVAILABLE",
        "state": {
            "camera_position": "wide angle",
            "subject_positions": {"a": "left side of desk"},
            "lighting": "sunset",
            "last_action": "sitting",
        },
    }
    kwargs = _contract_kwargs(
        execution_result=candidate_result,
        final_prompt=candidate_result.text,
        story_authority=story_auth,
        actual_ending=actual_ending,
    )
    snapshot = evaluate_production_contract(**kwargs)
    audit_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_CONTRACT_AUDIT")
    assert audit_check.status == "PASS", audit_check.evidence
    assert audit_check.evidence["compiler_prompt_parity"] == "PASS"
    assert audit_check.evidence["server_recompiled_prompt_sha256"] == candidate_result.sha256


def test_contract_recompile_same_scene_continuation_preserves_previous_ending() -> None:
    """2. SAME_SCENE_CONTINUATION with previous approved ending DOES include
    it in recompile and validates match."""
    spec = _spec()
    prev_ending = {
        "camera_position": "medium shot",
        "subject_positions": {"a": "center"},
        "lighting": "golden hour",
        "last_action": "standing",
    }
    candidate_result = project_h3_execution_prompt(
        spec,
        speaker_audio_tags={"a": "<Audio 1>"},
        previous_approved_ending=prev_ending,
    )
    story_auth = {
        "valid": True,
        "act_id": "a",
        "scene_id": "s1",
        "beat_id": "b2",
        "scene_transition_authority": "SAME_SCENE_CONTINUATION",
    }
    actual_ending = {"status": "AVAILABLE", "state": prev_ending}
    kwargs = _contract_kwargs(
        execution_result=candidate_result,
        final_prompt=candidate_result.text,
        story_authority=story_auth,
        actual_ending=actual_ending,
    )
    snapshot = evaluate_production_contract(**kwargs)
    audit_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_CONTRACT_AUDIT")
    assert audit_check.status == "PASS", audit_check.evidence
    assert audit_check.evidence["compiler_prompt_parity"] == "PASS"
    assert audit_check.evidence["server_recompiled_prompt_sha256"] == candidate_result.sha256


def test_contract_recompile_new_scene_reestablish_tampered_ending_fails() -> None:
    """3. Tampered ending on NEW_SCENE_REESTABLISH fails closed with SHADOW_ORIGIN."""
    spec = _spec()
    prev_ending = {"camera_position": "close up"}
    # Candidate was improperly compiled WITH previous ending
    candidate_result = project_h3_execution_prompt(
        spec,
        speaker_audio_tags={"a": "<Audio 1>"},
        previous_approved_ending=prev_ending,
    )
    story_auth = {
        "valid": True,
        "act_id": "a",
        "scene_id": "s2",
        "beat_id": "b1",
        "scene_transition_authority": "NEW_SCENE_REESTABLISH",
    }
    actual_ending = {"status": "AVAILABLE", "state": prev_ending}
    kwargs = _contract_kwargs(
        execution_result=candidate_result,
        final_prompt=candidate_result.text,
        story_authority=story_auth,
        actual_ending=actual_ending,
    )
    snapshot = evaluate_production_contract(**kwargs)
    audit_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_CONTRACT_AUDIT")
    assert audit_check.status == "BLOCK"
    assert "SHADOW_ORIGIN" in audit_check.reason
    assert audit_check.evidence["compiler_prompt_parity"] == "FAIL"


def test_contract_recompile_drift_without_authority_fails_closed() -> None:
    """4. Candidate compiled without ending, but authority is SAME_SCENE_CONTINUATION -> fails closed."""
    spec = _spec()
    prev_ending = {"camera_position": "medium shot"}
    # Candidate was compiled WITHOUT ending, but scene is continuous
    candidate_result = project_h3_execution_prompt(
        spec,
        speaker_audio_tags={"a": "<Audio 1>"},
        previous_approved_ending=None,
    )
    story_auth = {
        "valid": True,
        "act_id": "a",
        "scene_id": "s1",
        "beat_id": "b2",
        "scene_transition_authority": "SAME_SCENE_CONTINUATION",
    }
    actual_ending = {"status": "AVAILABLE", "state": prev_ending}
    kwargs = _contract_kwargs(
        execution_result=candidate_result,
        final_prompt=candidate_result.text,
        story_authority=story_auth,
        actual_ending=actual_ending,
    )
    snapshot = evaluate_production_contract(**kwargs)
    audit_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_CONTRACT_AUDIT")
    assert audit_check.status == "BLOCK"
    assert "SHADOW_ORIGIN" in audit_check.reason
    assert audit_check.evidence["compiler_prompt_parity"] == "FAIL"


def test_contract_shadow_origin_strictly_retained_on_prompt_tampering() -> None:
    """5. SHADOW_ORIGIN audit strictly retained when prompt actually drifts under NEW_SCENE_REESTABLISH."""
    spec = _spec()
    real_result = project_h3_execution_prompt(
        spec,
        speaker_audio_tags={"a": "<Audio 1>"},
        previous_approved_ending=None,
    )
    shadow_text = real_result.text + "\n\nUnauthorized injected instructions."
    shadow_sha = hashlib.sha256(shadow_text.encode("utf-8")).hexdigest()
    forged_result = real_result.model_copy(update={"text": shadow_text, "sha256": shadow_sha})

    story_auth = {
        "valid": True,
        "act_id": "a",
        "scene_id": "s2",
        "beat_id": "b1",
        "scene_transition_authority": "NEW_SCENE_REESTABLISH",
    }
    kwargs = _contract_kwargs(
        execution_result=forged_result,
        final_prompt=shadow_text,
        story_authority=story_auth,
    )
    kwargs["prompt_master"] = {"sha256": shadow_sha, "execution_sha256": shadow_sha}
    kwargs["runtime_workflow"] = {"profile": "p1", "prompt_sha256": shadow_sha, "injection_valid": True}

    snapshot = evaluate_production_contract(**kwargs)
    audit_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_CONTRACT_AUDIT")
    assert audit_check.status == "BLOCK"
    assert "SHADOW_ORIGIN" in audit_check.reason
    assert audit_check.evidence["compiler_prompt_parity"] == "FAIL"


# ==============================================================================
# 2. EPISODE ASSEMBLY LINEAGE VALIDATION TESTS (9 tests)
# ==============================================================================


def _mock_clip_assembly_pair(
    tmp_path: Path,
    *,
    clip_index: int,
    workflow_mode: str | None,
    scene_transition_mode: str | None,
    previous_clip_index: int | None,
    previous_canonical_clip_id: uuid.UUID | None = None,
    clip_id: uuid.UUID | None = None,
) -> SimpleNamespace:
    video = tmp_path / f"video_{clip_index}.mp4"
    latent = tmp_path / f"latent_{clip_index}.safetensors"
    if not video.exists():
        video.write_bytes(b"dummy_video")
    if not latent.exists():
        latent.write_bytes(b"dummy_latent")

    metadata: dict[str, object] = {}
    if workflow_mode is not None:
        metadata["workflow_mode"] = workflow_mode
    if scene_transition_mode is not None:
        metadata["scene_transition_mode"] = scene_transition_mode
    if previous_clip_index is not None:
        metadata["previous_clip_index"] = previous_clip_index

    candidate = SimpleNamespace(
        canonical_video_path=str(video),
        canonical_latent_path=str(latent),
        clip_spec_json={
            "dialogue_turns": [{"speaker_key": "s1"}],
            "bindings": [{"speaker_key": "s1", "character_label": "A", "audio_slot_index": 1}],
            "first_speaker": "s1",
            "last_speaker": "s1",
        },
        workflow_snapshot_json={"metadata": metadata},
        production_contract_snapshot_json={
            "story_authority": {
                "scene_transition_authority": scene_transition_mode,
            }
        },
    )
    return SimpleNamespace(
        id=clip_id or uuid.uuid4(),
        clip_index=clip_index,
        status=SimpleNamespace(value="ACCEPTED"),
        canonical_candidate=candidate,
        previous_canonical_clip_id=previous_canonical_clip_id,
        expected_first_speaker=None,
        expected_last_speaker=None,
        actual_first_speaker=None,
        actual_last_speaker=None,
    )


def _validate_clips(tmp_path: Path, monkeypatch, clips: list[SimpleNamespace]) -> dict:
    settings = SimpleNamespace(
        resolved_canonical_video_root=tmp_path.resolve(),
        resolved_canonical_latent_root=tmp_path.resolve(),
    )
    monkeypatch.setattr(episode_assembly, "_sha256", lambda _path: "hash")
    monkeypatch.setattr(
        episode_assembly,
        "_probe",
        lambda _path: {
            "streams": [
                {"codec_type": "video", "width": 736, "height": 416},
                {"codec_type": "audio", "sample_rate": "32000"},
            ],
            "format": {"duration": "1.0"},
        },
    )
    monkeypatch.setattr(episode_assembly, "_filter_events", lambda *_args: [])
    monkeypatch.setattr(episode_assembly, "_mean_volume_db", lambda *_args, **_kwargs: -20.0)
    episode = SimpleNamespace(clips=clips, project=SimpleNamespace(settings_json={}))
    return validate_episode(None, episode, settings, allow_incomplete_speaker_boundaries=True)


def test_assembly_clip1_start_passes(tmp_path: Path, monkeypatch) -> None:
    """6. Clip 1 START, previous_clip_index=None -> PASS."""
    clip1 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=1,
        workflow_mode="START",
        scene_transition_mode=None,
        previous_clip_index=None,
    )
    report = _validate_clips(tmp_path, monkeypatch, [clip1])
    assert report["passed"] is True
    assert report["critical_failures"] == []


def test_assembly_clip2_continue_same_scene_passes(tmp_path: Path, monkeypatch) -> None:
    """7. Clip 2+ CONTINUE SAME_SCENE_CONTINUATION, previous_clip_index=1 -> PASS."""
    id1 = uuid.uuid4()
    clip1 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=1,
        workflow_mode="START",
        scene_transition_mode=None,
        previous_clip_index=None,
        clip_id=id1,
    )
    clip2 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=2,
        workflow_mode="CONTINUE",
        scene_transition_mode="SAME_SCENE_CONTINUATION",
        previous_clip_index=1,
        previous_canonical_clip_id=id1,
    )
    report = _validate_clips(tmp_path, monkeypatch, [clip1, clip2])
    assert report["passed"] is True
    assert report["critical_failures"] == []


def test_assembly_clip2_start_new_scene_passes(tmp_path: Path, monkeypatch) -> None:
    """8. Clip 2+ START NEW_SCENE_REESTABLISH, previous_clip_index=None -> PASS."""
    id1 = uuid.uuid4()
    clip1 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=1,
        workflow_mode="START",
        scene_transition_mode=None,
        previous_clip_index=None,
        clip_id=id1,
    )
    clip2 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=2,
        workflow_mode="START",
        scene_transition_mode="NEW_SCENE_REESTABLISH",
        previous_clip_index=None,
        previous_canonical_clip_id=id1,
    )
    report = _validate_clips(tmp_path, monkeypatch, [clip1, clip2])
    assert report["passed"] is True
    assert report["critical_failures"] == []


def test_assembly_clip2_start_without_new_scene_fails(tmp_path: Path, monkeypatch) -> None:
    """9. Clip 2+ START without NEW_SCENE_REESTABLISH -> FAIL closed."""
    id1 = uuid.uuid4()
    clip1 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=1,
        workflow_mode="START",
        scene_transition_mode=None,
        previous_clip_index=None,
        clip_id=id1,
    )
    clip2 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=2,
        workflow_mode="START",
        scene_transition_mode="SAME_SCENE_CONTINUATION",
        previous_clip_index=None,
        previous_canonical_clip_id=id1,
    )
    report = _validate_clips(tmp_path, monkeypatch, [clip1, clip2])
    assert report["passed"] is False
    assert any("START workflow requires NEW_SCENE_REESTABLISH" in f for f in report["critical_failures"])


def test_assembly_clip2_start_new_scene_with_prev_clip_idx_fails(tmp_path: Path, monkeypatch) -> None:
    """10. Clip 2+ START with NEW_SCENE_REESTABLISH but previous_clip_index is NOT None -> FAIL closed."""
    id1 = uuid.uuid4()
    clip1 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=1,
        workflow_mode="START",
        scene_transition_mode=None,
        previous_clip_index=None,
        clip_id=id1,
    )
    clip2 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=2,
        workflow_mode="START",
        scene_transition_mode="NEW_SCENE_REESTABLISH",
        previous_clip_index=1,  # ILLEGAL: START must not load latent
        previous_canonical_clip_id=id1,
    )
    report = _validate_clips(tmp_path, monkeypatch, [clip1, clip2])
    assert report["passed"] is False
    assert any("new scene re-establish must not load a previous latent" in f for f in report["critical_failures"])


def test_assembly_clip2_continue_with_new_scene_fails(tmp_path: Path, monkeypatch) -> None:
    """11. Clip 2+ CONTINUE with NEW_SCENE_REESTABLISH -> FAIL closed."""
    id1 = uuid.uuid4()
    clip1 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=1,
        workflow_mode="START",
        scene_transition_mode=None,
        previous_clip_index=None,
        clip_id=id1,
    )
    clip2 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=2,
        workflow_mode="CONTINUE",
        scene_transition_mode="NEW_SCENE_REESTABLISH",
        previous_clip_index=1,
        previous_canonical_clip_id=id1,
    )
    report = _validate_clips(tmp_path, monkeypatch, [clip1, clip2])
    assert report["passed"] is False
    assert any("CONTINUE workflow is incompatible with NEW_SCENE_REESTABLISH" in f for f in report["critical_failures"])


def test_assembly_clip2_continue_with_wrong_prev_clip_idx_fails(tmp_path: Path, monkeypatch) -> None:
    """12. Clip 3 CONTINUE with wrong previous_clip_index (e.g. 1 instead of 2) -> FAIL closed."""
    id1 = uuid.uuid4()
    id2 = uuid.uuid4()
    clip1 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=1,
        workflow_mode="START",
        scene_transition_mode=None,
        previous_clip_index=None,
        clip_id=id1,
    )
    clip2 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=2,
        workflow_mode="CONTINUE",
        scene_transition_mode="SAME_SCENE_CONTINUATION",
        previous_clip_index=1,
        previous_canonical_clip_id=id1,
        clip_id=id2,
    )
    clip3 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=3,
        workflow_mode="CONTINUE",
        scene_transition_mode="SAME_SCENE_CONTINUATION",
        previous_clip_index=1,  # WRONG: should be 2
        previous_canonical_clip_id=id2,
    )
    report = _validate_clips(tmp_path, monkeypatch, [clip1, clip2, clip3])
    assert report["passed"] is False
    assert any("clip 3 workflow latent LOAD index is invalid" in f for f in report["critical_failures"])


def test_assembly_clip2_continue_with_missing_prev_clip_idx_fails(tmp_path: Path, monkeypatch) -> None:
    """13. Clip 2 CONTINUE with missing previous_clip_index -> FAIL closed."""
    id1 = uuid.uuid4()
    clip1 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=1,
        workflow_mode="START",
        scene_transition_mode=None,
        previous_clip_index=None,
        clip_id=id1,
    )
    clip2 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=2,
        workflow_mode="CONTINUE",
        scene_transition_mode="SAME_SCENE_CONTINUATION",
        previous_clip_index=None,  # Missing!
        previous_canonical_clip_id=id1,
    )
    report = _validate_clips(tmp_path, monkeypatch, [clip1, clip2])
    assert report["passed"] is False
    assert any("clip 2 workflow latent LOAD index is invalid" in f for f in report["critical_failures"])


def test_assembly_clip_missing_workflow_mode_fails(tmp_path: Path, monkeypatch) -> None:
    """14. Clip 2 missing workflow_mode metadata -> FAIL closed."""
    id1 = uuid.uuid4()
    clip1 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=1,
        workflow_mode="START",
        scene_transition_mode=None,
        previous_clip_index=None,
        clip_id=id1,
    )
    clip2 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=2,
        workflow_mode=None,  # Missing!
        scene_transition_mode="SAME_SCENE_CONTINUATION",
        previous_clip_index=1,
        previous_canonical_clip_id=id1,
    )
    report = _validate_clips(tmp_path, monkeypatch, [clip1, clip2])
    assert report["passed"] is False
    assert any("clip 2 workflow mode metadata is missing" in f for f in report["critical_failures"])


# ==============================================================================
# 3. MULTI-SCENE END-TO-END DRY ASSEMBLY VALIDATION (1 test)
# ==============================================================================


def test_assembly_multi_scene_e2e_dry_validation(tmp_path: Path, monkeypatch) -> None:
    """15. Full multi-scene episode dry validation:
    Scene 1: Clip 1 (START), Clip 2 (CONTINUE), Clip 3 (CONTINUE)
    Scene 2: Clip 4 (START, NEW_SCENE_REESTABLISH, previous_clip_index=None)
    Result: Clean PASS with 0 critical failures."""
    id1 = uuid.uuid4()
    id2 = uuid.uuid4()
    id3 = uuid.uuid4()
    id4 = uuid.uuid4()

    clip1 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=1,
        workflow_mode="START",
        scene_transition_mode=None,
        previous_clip_index=None,
        clip_id=id1,
    )
    clip2 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=2,
        workflow_mode="CONTINUE",
        scene_transition_mode="SAME_SCENE_CONTINUATION",
        previous_clip_index=1,
        previous_canonical_clip_id=id1,
        clip_id=id2,
    )
    clip3 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=3,
        workflow_mode="CONTINUE",
        scene_transition_mode="SAME_SCENE_CONTINUATION",
        previous_clip_index=2,
        previous_canonical_clip_id=id2,
        clip_id=id3,
    )
    clip4 = _mock_clip_assembly_pair(
        tmp_path,
        clip_index=4,
        workflow_mode="START",
        scene_transition_mode="NEW_SCENE_REESTABLISH",
        previous_clip_index=None,  # Clean start for new scene
        previous_canonical_clip_id=id3,
        clip_id=id4,
    )

    report = _validate_clips(tmp_path, monkeypatch, [clip1, clip2, clip3, clip4])
    assert report["passed"] is True, f"Failed with: {report["critical_failures"]}"
    assert report["critical_failures"] == []
    assert len(report["media"]) == 4
