"""T2-H0C shared test fixture: real, legitimately-passing strict-contract
evidence, and a Mock `WorkflowInjector` that faithfully reflects whatever
references/prompt a real call actually supplies.

Production contract evaluation (`production/candidate_generation.py`) is
now UNCONDITIONAL for every real Candidate-generation entry point (fresh,
reroll, SPEAKER_FIX_5CTX retry) -- removing the historical
`if request.production_contract_json:` truthiness bypass. Any unit test
that calls `prepare_candidate_generation()` must therefore supply data
that legitimately satisfies the full strict contract, including T2-H0A's
server-side recompile parity check (the submitted `prompt` must be
BYTE-IDENTICAL to what a fresh invocation of the one real compiler,
`project_h3_execution_prompt`, produces for the exact typed inputs the
contract's own recompute step uses).

Built once here and reused across every affected test file -- never
hand-copy this recipe, and never solve a failing test by weakening the
contract or adding a bypass.
"""

from __future__ import annotations

import hashlib
from typing import Any
from unittest.mock import Mock

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.workflows.injector import InjectedWorkflow, WorkflowInjector


def valid_contract_kwargs(
    *,
    purpose: str = "advance the plan",
    workflow_role: str = "START",
    with_dialogue: bool = False,
    speaker_key: str = "a",
    previous_ending: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A single-Subject, single-Speaker Clip (silent by default) that
    legitimately passes every real production-contract check. Returns the
    kwargs to splat into `CandidateGenerationRequest(...)`: `prompt`,
    `clip_spec_json`, `quality_gate_json`, `production_contract_json`.

    Pass `with_dialogue=True` for tests whose `references` include an
    AUDIO reference: the real `H3_PROMPT_CONTRACT_AUDIT` check correctly
    flags an AUDIO reference for a speaker with zero dialogue turns as an
    unmapped/unused voice reference (exactly the defect class the N1/N2
    "zero unused voice reference" work this session was about) -- a
    silent test needing an AUDIO reference for other reasons must give
    that speaker one real dialogue turn instead of omitting the check.

    Pass `previous_ending` (a dict with `description`/`environment_state`/
    `evidence.rendered_video_sha256`/`evidence.final_frame_sha256`) for a
    CONTINUE-mode Clip: both `ACTUAL_ENDING` and the
    `H3_PROMPT_SEMANTIC_COVERAGE` obligations `CANONICAL_ENTRY_STATE`/
    `PREVIOUS_APPROVED_ENDING` require it, and the compiled prompt must
    actually be compiled WITH it (`previous_approved_ending=...`) for the
    H0A recompute to match.
    """
    from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
    from h3_studio.planning.schemas import ClipSpec
    from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding

    binding = SpeakerBinding(
        speaker_key=speaker_key, subject_index=1, character_label="Character A",
        picture_slot_indexes=(1,), audio_slot_index=1,
    )
    dialogue_turns = (
        (DialogueTurn(order=1, speaker_key=speaker_key, text="Ready."),) if with_dialogue else ()
    )
    speaker_audio_tags = {speaker_key: "<Audio 1>"} if with_dialogue else {}
    speech_requirement = "OPTIONAL" if with_dialogue else "FORBIDDEN"
    speech_contract_mode = "DIALOGUE" if with_dialogue else "SILENT"
    spec = ClipSpec(
        purpose=purpose, story_intent="Continue the scene.",
        style="cinematic, late golden hour",
        continuity="continue the same authorized visual moment",
        camera="medium shot, minimal drift",
        actions="The subject holds their position.",
        audio="Harbor water and a soft sea breeze.",
        ending_state="The scene holds.",
        bindings=(binding,), present_subject_keys=(speaker_key,),
        dialogue_turns=dialogue_turns,
    )
    env_temporal = {"time_of_day": "afternoon", "lighting_phase": "golden hour"}
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags=speaker_audio_tags,
        environment_authority=env_temporal,
        previous_approved_ending=previous_ending,
        workflow_role=workflow_role,
        speech_requirement=speech_requirement,
    )
    final_prompt = result.text
    prompt_sha256 = hashlib.sha256(final_prompt.strip().encode("utf-8")).hexdigest()

    clip_spec_json = spec.model_dump(mode="json")
    clip_spec_json["proposal_sha256"] = "x" * 64
    clip_spec_json["compiled_authority_hash"] = "y" * 64
    clip_spec_json["planned_ending_state"] = {
        "description": "The scene holds, calm and resolved.",
        "character_states": {speaker_key: "standing calmly"},
        "environment_state": {"lighting": "golden hour"},
        "camera_state": {"framing": "medium shot"},
        "story_state": {"beat": "b"},
        "speaker_boundary": {"active_speaker": None},
    }

    quality_gate_json = {
        "passed": True,
        "stages": {"CLIP_PURPOSE": {"status": "PASS", "issues": []}},
        "h3_execution_prompt": result.model_dump(mode="json"),
        "h3_execution_prompt_sha256": result.sha256,
        "speaker_audio_tags": speaker_audio_tags,
        "speech_requirement": speech_requirement,
        "effective_new_footage_sec": None,
        "continuation_prompt_timeline": None,
        "prompt_sha256": prompt_sha256,
    }
    production_contract_json = {
        "scope": {"act_id": "a", "scene_id": "s", "beat_id": "b"},
        "story_authority": {"valid": True, "act_id": "a", "scene_id": "s", "beat_id": "b"},
        "pacing_authority": {
            "status": "PASS", "beat_id": "b", "min_clip_budget": 1,
            "target_clip_budget": 1, "max_clip_budget": 3, "accepted_clip_count": 0,
        },
        "runtime_budget": {"status": "PASS"},
        "previous_canonical_authority": {},
        "actual_ending_authority": (
            {"source": "APPROVED_CANONICAL", "state": previous_ending}
            if previous_ending
            else {}
        ),
        "environment_authority": {"current_temporal_state": env_temporal},
        "speech_contract": {
            "mode": speech_contract_mode,
            **(
                {
                    "dialogue_turns": ({"speaker_key": speaker_key, "text": "Ready."},),
                    "active_speakers": (speaker_key,),
                }
                if with_dialogue
                else {}
            ),
        },
    }
    return {
        "prompt": final_prompt,
        "clip_spec_json": clip_spec_json,
        "quality_gate_json": quality_gate_json,
        "production_contract_json": production_contract_json,
    }


def mock_workflow_injector(
    *,
    workflow_mode: str,
    video_context: int | None = None,
    audio_context: int | None = None,
) -> Mock:
    """A `Mock(spec=WorkflowInjector)` whose `.build()` faithfully
    reflects whatever `references`/`prompt` the real call actually
    supplies -- required for the real, live REFERENCE_AUTHORITY /
    VOICE_AUTHORITY / PROMPT_DIALOGUE_PARITY checks
    (`production/candidate_generation.py`) to evaluate for real instead
    of failing unconditionally against a static, reference-blind graph.
    """
    injector = Mock(spec=WorkflowInjector)
    # `registry`/`loader` are only ever set as instance attributes in
    # `WorkflowInjector.__init__`, so `Mock(spec=WorkflowInjector)`
    # restricts attribute ACCESS to what's visible on the class and
    # raises AttributeError before the real
    # `resolve_workflow_runtime_geometry` resolver is even reached.
    # Explicitly assigning them here (allowed regardless of spec) plus
    # tests/conftest.py's autouse `_mock_workflow_injector_runtime_geometry`
    # fixture (which recognizes a Mock manifest/loader and returns a
    # legitimate, valid `WorkflowRuntimeGeometry`) lets RUNTIME_BUDGET
    # evaluate for real.
    injector.registry = Mock()
    injector.registry.get.return_value = Mock()
    injector.loader = Mock()

    def _build(request: object) -> InjectedWorkflow:
        references = getattr(request, "references", ()) or ()
        prompt: dict[str, object] = {
            "92": {
                "class_type": "SaveVideo",
                "inputs": {"filename_prefix": "candidate"},
            },
            # candidate_generation.py's PROMPT_DIALOGUE_PARITY check
            # requires every authorized dialogue turn's exact text to
            # appear literally somewhere in the injected ComfyUI graph.
            "1": {
                "class_type": "CLIPTextEncode",
                "inputs": {"text": getattr(request, "prompt", "")},
            },
        }
        for index, ref in enumerate(references):
            if ref.slot_kind is ReferenceSlotKind.PICTURE:
                prompt[f"picture-{index}"] = {
                    "class_type": "LoadImage",
                    "inputs": {"image": ref.input_path},
                }
            elif ref.slot_kind is ReferenceSlotKind.AUDIO:
                prompt[f"audio-{index}"] = {
                    "class_type": "LoadAudio",
                    "inputs": {"audio": ref.input_path},
                }
        return InjectedWorkflow(
            prompt=prompt,
            metadata={
                "workflow_mode": workflow_mode,
                "output_nodes": {
                    "video": "92",
                    "latent": "167",
                },
                "video_context": video_context,
                "audio_context": audio_context,
            },
        )

    injector.build.side_effect = _build
    return injector
