"""T2-H0A -- production/contract.py's H3_PROMPT_CONTRACT_AUDIT gate must
bind the submitted prompt to a fresh, server-side recompilation from
backend-owned typed authority, never trust a persisted/caller-supplied
H3ExecutionPromptResult or audit blob as proof of compiler origin.

Historical defect: the old gate only re-validated that a PERSISTED
H3PromptContractAudit blob was internally self-consistent with the
submitted prompt's hash. A caller able to hand-author `final_prompt` (the
historical Q2-C3 shadow-prompt shape) could equally hand-author a
structurally valid H3ExecutionPromptResult/audit blob to match it,
reproducing the same origin bypass under a different name.

Fix: recompile server-side via the ONE real compiler
(project_h3_execution_prompt) from the same typed ClipSpec + kwargs
candidate_adapter.py used, and compare SHA256 against the actual
submitted prompt. Only a prompt a fresh compiler invocation would itself
produce can pass.
"""

from __future__ import annotations

import hashlib

from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.contract import evaluate_production_contract, text_sha256
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding

A = SpeakerBinding(
    speaker_key="a", subject_index=1, character_label="Character A",
    picture_slot_indexes=(1,), audio_slot_index=1,
)


def _spec() -> ClipSpec:
    return ClipSpec(
        purpose="advance the plan", story_intent="Continue the scene.",
        style="cinematic, late golden hour",
        continuity="continue the same authorized visual moment",
        camera="medium shot, minimal drift",
        actions="The subject holds their position.",
        audio="Harbor water and a soft sea breeze.",
        ending_state="The scene holds.",
        bindings=(A,), present_subject_keys=("a",),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Ready."),),
    )


_REFERENCE_OK = {
    "schema_version": "r4f-v1", "valid": True, "errors": [],
    "picture_bindings": [], "audio_bindings": [],
}
_VOICE_OK = {
    "schema_version": "r4s-v1", "valid": True,
    "required_primary_voice_references": 1, "bindings": [],
}


def _base_kwargs(*, execution_result, final_prompt: str, quality_extra: dict | None = None) -> dict:
    quality = {
        "passed": True,
        "stages": {"CLIP_PURPOSE": {"status": "PASS", "issues": []}},
        "h3_execution_prompt": execution_result.model_dump(mode="json"),
        "h3_execution_prompt_sha256": execution_result.sha256,
        "speaker_audio_tags": {"a": "<Audio 1>"},
        "speech_requirement": "OPTIONAL",
        "effective_new_footage_sec": None,
        "continuation_prompt_timeline": None,
        **(quality_extra or {}),
    }
    return {
        "scope": {
            "project_id": "p", "episode_id": "e", "act_id": "a", "scene_id": "s",
            "beat_id": "b", "clip_id": "c", "workflow_role": "START",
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
        "prompt_master": {"sha256": text_sha256(final_prompt), "execution_sha256": text_sha256(final_prompt)},
        "runtime_workflow": {
            "profile": "p1", "prompt_sha256": text_sha256(final_prompt), "injection_valid": True,
        },
        "final_prompt": final_prompt,
        "output_authority": {"candidate_namespace": "candidates/1", "latent_namespace": "latents/1"},
        "quality_gate": quality,
        "strict_evidence": True,
        "selected_references": (),
    }


def test_real_compiler_output_passes_the_audit_gate() -> None:
    """A prompt genuinely produced by project_h3_execution_prompt, with the
    matching typed evidence a real submission would carry, must PASS --
    server recompilation reproduces it exactly."""
    spec = _spec()
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    kwargs = _base_kwargs(execution_result=result, final_prompt=result.text)
    snapshot = evaluate_production_contract(**kwargs)
    audit_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_CONTRACT_AUDIT")
    assert audit_check.status == "PASS", audit_check.evidence
    assert audit_check.evidence["produced_via_real_compiler"] is True
    assert audit_check.evidence["compiler_prompt_parity"] == "PASS"
    assert (
        audit_check.evidence["server_recompiled_prompt_sha256"]
        == audit_check.evidence["candidate_prompt_sha256"]
    )


def test_hand_authored_shadow_prompt_with_self_consistent_forged_audit_fails_on_origin() -> None:
    """Reproduce the actual historical Q2-C3 attack shape: a hand-authored
    non-official prompt, paired with a self-consistent, hand-crafted
    H3ExecutionPromptResult/audit evidence whose SHA values all agree with
    each other and with the submitted prompt. This must FAIL, and it must
    fail because the backend's own real-compiler recompilation does not
    match the supplied shadow prompt (SHADOW_ORIGIN) -- not merely because
    the text looks structurally malformed."""
    spec = _spec()
    real_result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})

    # A hand-authored prompt: well-formed enough to not trip a bare
    # grammar/structure scan, but never produced by the real compiler for
    # this ClipSpec (it silently adds a fabricated line of business the
    # real compiler never wrote).
    shadow_text = real_result.text + "\n\nFabricated shadow-origin instruction line."
    shadow_sha = hashlib.sha256(shadow_text.encode("utf-8")).hexdigest()

    # A self-consistent, hand-crafted H3ExecutionPromptResult matching the
    # shadow text exactly -- this is the "reconstruct a structurally valid
    # result to match" bypass the old gate was vulnerable to.
    forged_result = real_result.model_copy(update={"text": shadow_text, "sha256": shadow_sha})

    quality_extra = {
        "h3_execution_prompt": forged_result.model_dump(mode="json"),
        "h3_execution_prompt_sha256": forged_result.sha256,
        # A hand-crafted, internally self-consistent audit blob -- the old
        # gate trusted exactly this shape as proof of origin.
        "h3_prompt_contract_audit": {
            "speech_requirement": "OPTIONAL", "dialogue_mode": "DIALOGUE",
            "expected_turn_count": 1, "expected_dialogue_texts": ("Ready.",),
            "actual_dialogue_tag_count": 1, "actual_exact_dialogue_occurrence_count": 1,
            "speaker_order": ("a",), "subject_to_speaker_mapping": {"1": "a"},
            "staged_audio_reference_count": 1, "mapped_audio_reference_count": 1,
            "active_speakers": ("a",), "camera_instruction_count": 1,
            "transition_instruction_count": 1,
            "compiler_h3_prompt_sha256": shadow_sha,
            "final_comfy_h3_prompt_sha256": shadow_sha,
            "prompt_parity": "PASS",
            "blocking_violations": (),
        },
    }
    kwargs = _base_kwargs(execution_result=forged_result, final_prompt=shadow_text, quality_extra=quality_extra)
    kwargs["prompt_master"] = {"sha256": shadow_sha, "execution_sha256": shadow_sha}
    kwargs["runtime_workflow"] = {"profile": "p1", "prompt_sha256": shadow_sha, "injection_valid": True}

    snapshot = evaluate_production_contract(**kwargs)
    audit_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_CONTRACT_AUDIT")

    assert audit_check.status == "BLOCK"
    assert not snapshot.ready_to_render
    # The failure must be the parity/origin reason specifically, not a bare
    # grammar/structural failure -- this is the actual Q2-C3 loophole shape.
    assert "SHADOW_ORIGIN" in audit_check.reason
    assert audit_check.evidence["compiler_prompt_parity"] == "FAIL"
    assert (
        audit_check.evidence["server_recompiled_prompt_sha256"]
        != audit_check.evidence["candidate_prompt_sha256"]
    )
    # The server-recompiled hash must equal the REAL compiler's own output
    # for this ClipSpec -- proving the gate actually recompiled, rather than
    # merely rejecting on some other unrelated basis.
    assert audit_check.evidence["server_recompiled_prompt_sha256"] == real_result.sha256


def test_compiler_is_deterministic_for_identical_typed_inputs() -> None:
    """Precondition for trusting exact-text/SHA comparison: the real
    compiler must be a pure function of its typed inputs -- no timestamps,
    random ordering, or environment-dependent prose may make two
    invocations with identical inputs differ."""
    spec = _spec()
    first = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    second = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>"})
    assert first.text == second.text
    assert first.sha256 == second.sha256
