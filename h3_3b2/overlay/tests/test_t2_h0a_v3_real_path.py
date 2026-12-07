"""T2-H0A -- production/contract.py's H3_PROMPT_CONTRACT_AUDIT gate for
`H3_TIMELINE_FIRST_HYBRID_REF2VA_V3`.

Mirrors test_t2_h0a_prompt_contract_server_recompile.py's V1/V2 coverage,
but for V3's split verification: the gate must resolve the server-owned
frozen composition from `quality_gate_json["v3_frozen_composition"]`
(written only by candidate_adapter.py's trusted composition boundary,
never a caller-suppliable request field) and deterministically
re-finalize it -- NEVER re-invoke the (stochastic) Composer. Covers the
Q2-C3-shaped fake-draft attack and the authority-invalidation attack,
both through this real `evaluate_production_contract` call site
specifically (not just prompt_composition_v3.py's own isolated unit
tests of `verify_v3_prompt_origin`).
"""

from __future__ import annotations

import uuid

import pytest

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.planning.candidate_adapter import build_candidate_generation_request
from h3_studio.planning.prompt_composition_v3 import (
    H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
    FakePromptComposer,
)
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.contract import evaluate_production_contract, text_sha256
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.workflows.injector import ReferenceInjection

A = SpeakerBinding(
    speaker_key="zara",
    subject_index=1,
    character_label="Zara",
    picture_slot_indexes=(1,),
    audio_slot_index=1,
)
B = SpeakerBinding(
    speaker_key="mo",
    subject_index=2,
    character_label="Mo",
    picture_slot_indexes=(2,),
    audio_slot_index=2,
)


def _spec(
    *, camera: str = "A restrained medium two-shot holding both subjects readable."
) -> ClipSpec:
    return ClipSpec(
        purpose="qualification fixture",
        story_intent="Zara shares an honest account with Mo.",
        style="Stylized 3D animation, late golden-hour light.",
        continuity="Remain in the same harbor geography with the same clothing, props, and environment.",
        camera=camera,
        actions="Zara gestures toward the harbor.",
        audio="Harbor water and light wind.",
        ending_state="Zara and Mo settle into the ending composition.",
        bindings=(A, B),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="I kept the old compass beside me through storms.",
                listener_behavior="Mo watches with relaxed closed lips.",
            ),
        ),
        first_speaker="zara",
        last_speaker="zara",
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


def _packet() -> StoryPacket:
    """Minimal real StoryPacket supplying a resolved effective_new_footage_sec
    -- required since V3 fails closed (V3_EFFECTIVE_FOOTAGE_UNRESOLVED) rather
    than silently defaulting to a zero-second speech budget."""
    return StoryPacket(
        episode_title="Fixture Episode",
        act_title="Act",
        scene_title="Scene",
        beat_title="Beat",
        goal="goal",
        conflict="conflict",
        required_change="change",
        valid_speakers=("zara", "mo"),
        speech_production_envelope={"effective_new_footage_sec": 5.17},
    )


async def _request_for(spec: ClipSpec):
    return await build_candidate_generation_request(
        clip_id=uuid.uuid4(),
        workflow_profile_id=uuid.uuid4(),
        spec=spec,
        seed=9401,
        output_prefix="video/clip_001/candidate_001",
        latent_prefix="latent/clip",
        packet=_packet(),
        references=(
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png"
            ),
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, input_path="mo.png"
            ),
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.AUDIO, slot_index=1, input_path="zara.wav"
            ),
        ),
        prompt_profile=H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
        v3_composer=FakePromptComposer(),
        v3_composer_policy_text="TIMELINE_FIRST_POLICY_V1",
    )


def _contract_kwargs(*, final_prompt: str, quality_gate_json: dict, clip_spec_json: dict) -> dict:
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
        "story_authority": {"valid": True, "act_id": "a", "scene_id": "s", "beat_id": "b"},
        "pacing_authority": {"status": "PASS"},
        "runtime_budget": {
            "status": "PASS",
            "runtime_geometry": {
                "effective_new_duration_sec": 5.17,
                "fps": 24,
                "output_frames": 124,
            },
        },
        "previous_canonical_authority": {},
        "actual_ending_authority": {},
        "environment_authority": {},
        "reference_authority": _REFERENCE_OK,
        "speaker_voice_authority": _VOICE_OK,
        "speech_contract": {"mode": "DIALOGUE"},
        "clip_spec": clip_spec_json,
        "prompt_master": {
            "sha256": text_sha256(final_prompt),
            "execution_sha256": text_sha256(final_prompt),
        },
        "runtime_workflow": {
            "profile": "p1",
            "prompt_sha256": text_sha256(final_prompt),
            "injection_valid": True,
        },
        "final_prompt": final_prompt,
        "output_authority": {
            "candidate_namespace": "candidates/1",
            "latent_namespace": "latents/1",
        },
        "quality_gate": quality_gate_json,
        "strict_evidence": True,
        "selected_references": (),
    }


@pytest.mark.asyncio
async def test_real_v3_composition_passes_the_audit_gate() -> None:
    """A prompt genuinely produced through the real V3 pipeline, with the
    server-owned frozen composition a real submission would carry, must
    PASS -- deterministic re-finalization reproduces it exactly, and the
    Composer is not re-invoked (FakePromptComposer is only ever called
    once, during the original request build below)."""
    request = await _request_for(_spec())
    kwargs = _contract_kwargs(
        final_prompt=request.prompt,
        quality_gate_json=request.quality_gate_json,
        clip_spec_json=request.clip_spec_json,
    )
    snapshot = evaluate_production_contract(**kwargs)
    audit_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_CONTRACT_AUDIT")
    assert audit_check.status == "PASS", audit_check.evidence
    assert audit_check.evidence["produced_via_real_compiler"] is True
    assert audit_check.evidence["authority_change_detected"] is False
    assert (
        audit_check.evidence["server_recompiled_prompt_sha256"]
        == audit_check.evidence["candidate_prompt_sha256"]
    )


@pytest.mark.asyncio
async def test_v3_missing_frozen_composition_fails_shadow_origin() -> None:
    """A V3-profile submission with no server-owned frozen composition at
    all (e.g. a caller that set prompt_profile=V3 without ever going
    through candidate_adapter.py's real composition boundary) must FAIL
    -- there is nothing trustworthy to re-finalize."""
    request = await _request_for(_spec())
    quality = dict(request.quality_gate_json)
    quality["v3_frozen_composition"] = None
    kwargs = _contract_kwargs(
        final_prompt=request.prompt,
        quality_gate_json=quality,
        clip_spec_json=request.clip_spec_json,
    )
    snapshot = evaluate_production_contract(**kwargs)
    audit_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_CONTRACT_AUDIT")
    assert audit_check.status == "BLOCK"
    assert not snapshot.ready_to_render
    assert "SHADOW_ORIGIN" in audit_check.reason


@pytest.mark.asyncio
async def test_v3_q2c3_shaped_fake_draft_attack_fails() -> None:
    """Reproduce the Q2-C3 attack shape for V3: a hand-authored shadow
    prompt, paired with a self-consistent, hand-crafted
    v3_frozen_composition payload (real shape, fabricated SHA values) that
    would satisfy a naive self-consistency check. This must FAIL because
    the gate deterministically re-finalizes the CLAIMED frozen draft and
    compares against the submitted prompt -- since the attacker can only
    fabricate a *different* prompt text but not a *matching* frozen draft
    that re-finalizes to it (finalization is deterministic, not caller-
    controlled), the parity check catches the mismatch."""
    request = await _request_for(_spec())
    shadow_text = request.prompt + "\n\nFabricated shadow-origin instruction line."
    kwargs = _contract_kwargs(
        final_prompt=shadow_text,
        quality_gate_json=request.quality_gate_json,
        clip_spec_json=request.clip_spec_json,
    )
    snapshot = evaluate_production_contract(**kwargs)
    audit_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_CONTRACT_AUDIT")
    assert audit_check.status == "BLOCK"
    assert not snapshot.ready_to_render
    assert "SHADOW_ORIGIN" in audit_check.reason
    assert (
        audit_check.evidence["server_recompiled_prompt_sha256"]
        != audit_check.evidence["candidate_prompt_sha256"]
    )
    # The server-recompiled hash must equal the REAL pipeline's own output
    # for this ClipSpec -- proving the gate actually re-finalized, rather
    # than merely rejecting on some other unrelated basis.
    assert audit_check.evidence["server_recompiled_prompt_sha256"] == text_sha256(request.prompt)


@pytest.mark.asyncio
async def test_v3_authority_invalidation_attack_fails() -> None:
    """Directive requirement: accept a frozen composition for authority A
    (camera intent X), then attempt to reuse it after the Clip's camera
    authority changed to Y -- must FAIL even though re-finalizing the OLD
    frozen draft would still mechanically reproduce the OLD submitted
    prompt byte-for-byte, because current_authority_packet no longer
    matches frozen_packet."""
    request_a = await _request_for(
        _spec(camera="A restrained medium two-shot holding both subjects readable.")
    )
    # Same frozen composition (authority A), but the clip_spec now on file
    # (what the gate re-derives current authority from) reflects a real
    # camera change -- simulating the same Clip being re-submitted after a
    # genuine Rewrite without a fresh V3 composition. Route the changed
    # spec through the same real materialization path (a second real
    # request build) so the ONLY differing variable is the camera intent,
    # not an artifact of materialize_picture_authority/SpeechContract
    # derivation differing between a fresh vs. materialized ClipSpec.
    changed_spec = _spec(camera="A slow push-in on both subjects.")
    request_b = await _request_for(changed_spec)
    kwargs = _contract_kwargs(
        final_prompt=request_a.prompt,
        quality_gate_json=request_a.quality_gate_json,
        clip_spec_json=request_b.clip_spec_json,
    )
    snapshot = evaluate_production_contract(**kwargs)
    audit_check = next(c for c in snapshot.checks if c.key == "H3_PROMPT_CONTRACT_AUDIT")
    assert audit_check.status == "BLOCK"
    assert not snapshot.ready_to_render
    assert audit_check.evidence["authority_change_detected"] is True


@pytest.mark.asyncio
async def test_v3_dialogue_rewrite_cannot_reuse_old_frozen_composition() -> None:
    """A same-Clip rewrite is not a reroll: changed lexical authority must
    force a fresh V3 composition rather than reusing the old frozen draft."""
    request_a = await _request_for(_spec())
    changed_turn = DialogueTurn(
        order=1,
        speaker_key="zara",
        language="English",
        text="I kept the compass close when the weather turned.",
        listener_behavior="Mo watches with relaxed closed lips.",
    )
    changed_spec = _spec().model_copy(update={"dialogue_turns": (changed_turn,)})
    request_b = await _request_for(changed_spec)

    snapshot = evaluate_production_contract(
        **_contract_kwargs(
            final_prompt=request_a.prompt,
            quality_gate_json=request_a.quality_gate_json,
            clip_spec_json=request_b.clip_spec_json,
        )
    )
    audit_check = next(check for check in snapshot.checks if check.key == "H3_PROMPT_CONTRACT_AUDIT")
    assert audit_check.status == "BLOCK"
    assert not snapshot.ready_to_render
    assert audit_check.evidence["authority_change_detected"] is True
