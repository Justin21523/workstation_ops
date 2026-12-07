"""LF2-R4T-F14-G-R -- integration proof that the H3_PROMPT_SEMANTIC_COVERAGE
contract check is a REAL production gate: healthy evidence passes,
a genuinely broken REQUIRED semantic BLOCKs `ready_to_render`, a
reconstructed-vs-submitted prompt hash mismatch BLOCKs (never approves a
serialized copy while a different prompt would actually render), and
lenient/non-strict callers are unaffected (the check is simply absent).
"""

from __future__ import annotations

from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.contract import evaluate_production_contract, text_sha256
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding

A = SpeakerBinding(speaker_key="a", subject_index=1, character_label="Character A", picture_slot_indexes=(1,), audio_slot_index=1)


def _spec() -> ClipSpec:
    return ClipSpec(
        purpose="advance the plan", story_intent="Continue the scene.",
        style="cinematic, late golden hour", continuity="continue the same authorized visual moment",
        camera="medium shot, minimal drift", actions="The subject holds their position.",
        audio="Harbor water and a soft sea breeze.", ending_state="The scene holds.",
        bindings=(A,), present_subject_keys=("a",),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Ready."),),
    )


_REFERENCE_OK = {"schema_version": "r4t-f4-v1", "valid": True, "errors": [], "picture_bindings": [], "audio_bindings": []}
_VOICE_OK = {"schema_version": "r4s-v1", "valid": True, "required_primary_voice_references": 1, "bindings": []}


def _base_kwargs(*, execution_result, strict_evidence: bool) -> dict:
    quality = {
        "passed": True,
        "stages": {"CLIP_PURPOSE": {"status": "PASS", "issues": []}},
        "h3_execution_prompt": execution_result.model_dump(mode="json"),
        "h3_execution_prompt_sha256": execution_result.sha256,
    }
    return {
        "scope": {
            "project_id": "p", "episode_id": "e", "act_id": "a", "scene_id": "s", "beat_id": "b",
            "clip_id": "c", "workflow_role": "START",
        },
        "story_authority": {"valid": True, "act_id": "a", "scene_id": "s", "beat_id": "b"},
        "pacing_authority": {"status": "PASS"},
        "runtime_budget": {
            "status": "PASS",
            "runtime_geometry": {"effective_new_duration_sec": 5.0, "fps": 24, "output_frames": 120},
        },
        "previous_canonical_authority": {},
        "actual_ending_authority": {},
        "environment_authority": {},
        "reference_authority": _REFERENCE_OK,
        "speaker_voice_authority": _VOICE_OK,
        "speech_contract": {"mode": "DIALOGUE"},
        "clip_spec": _spec().model_dump(mode="json"),
        "prompt_master": {"sha256": execution_result.sha256},
        "runtime_workflow": {"profile": "p1", "prompt_sha256": execution_result.sha256, "injection_valid": True},
        "final_prompt": execution_result.text,
        "output_authority": {"candidate_namespace": "candidates/1", "latent_namespace": "latents/1"},
        "quality_gate": quality,
        "strict_evidence": strict_evidence,
    }


def test_healthy_evidence_passes_coverage_gate_under_strict_evidence() -> None:
    """This minimal test stub does not populate every OTHER strict-mode
    check's full evidence (BEAT_PACING/TEMPORAL_AUTHORITY/etc -- unrelated,
    pre-existing checks with their own evidence contracts) -- only
    H3_PROMPT_SEMANTIC_COVERAGE's own PASS/BLOCK status is asserted here."""
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    snapshot = evaluate_production_contract(**_base_kwargs(execution_result=result, strict_evidence=True))
    coverage_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_SEMANTIC_COVERAGE")
    assert coverage_check.status == "PASS", coverage_check.evidence


def test_broken_required_semantic_blocks_ready_to_render() -> None:
    """A hard semantic mutation (dropped action text) must BLOCK
    ready_to_render via H3_PROMPT_SEMANTIC_COVERAGE, using the existing
    PROMPT_COMPILER_INVARIANT_FAILED-class failure surface (proven at the
    candidate_generation.py call site, not duplicated here)."""
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    mutated_sections = dict(result.sections)
    mutated_sections["detailed_description"] = mutated_sections["detailed_description"].replace(
        spec.actions, ""
    )
    mutated_text = "\n\n".join(f"{k}:\n{v}" for k, v in mutated_sections.items())
    import hashlib
    mutated_result = result.model_copy(update={
        "sections": mutated_sections, "text": mutated_text,
        "sha256": hashlib.sha256(mutated_text.encode("utf-8")).hexdigest(),
    })
    kwargs = _base_kwargs(execution_result=mutated_result, strict_evidence=True)
    kwargs["final_prompt"] = mutated_text  # keep prompt_hash consistent with the mutated execution result
    snapshot = evaluate_production_contract(**kwargs)
    coverage_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_SEMANTIC_COVERAGE")
    assert coverage_check.status == "BLOCK"
    assert not snapshot.ready_to_render
    blocking_keys = {row["obligation_key"] for row in coverage_check.evidence["blocking_obligations"]}
    assert "ACTIONS_PERFORMANCE" in blocking_keys


def test_reconstructed_prompt_hash_mismatch_blocks_split_brain() -> None:
    """Coverage must never approve a serialized copy while a DIFFERENT
    prompt is what will actually be submitted -- proven by mismatching
    `final_prompt` against the reconstructed execution result's own hash."""
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    kwargs = _base_kwargs(execution_result=result, strict_evidence=True)
    kwargs["final_prompt"] = "a completely different prompt that was actually submitted"
    kwargs["prompt_master"]["sha256"] = text_sha256(kwargs["final_prompt"])
    kwargs["runtime_workflow"]["prompt_sha256"] = text_sha256(kwargs["final_prompt"])
    snapshot = evaluate_production_contract(**kwargs)
    coverage_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_SEMANTIC_COVERAGE")
    assert coverage_check.status == "BLOCK"
    assert not snapshot.ready_to_render


def test_non_strict_evidence_callers_are_unaffected() -> None:
    """Lenient/legacy callers (strict_evidence=False, the vast majority of
    direct unit-test callers, which do not supply the full evidence this
    check needs) must not be newly blocked -- the check is simply absent."""
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    kwargs = _base_kwargs(execution_result=result, strict_evidence=False)
    kwargs["quality_gate"] = {}  # no h3_execution_prompt at all -- would BLOCK under strict_evidence
    snapshot = evaluate_production_contract(**kwargs)
    assert not any(c.key == "H3_PROMPT_SEMANTIC_COVERAGE" for c in snapshot.checks)
