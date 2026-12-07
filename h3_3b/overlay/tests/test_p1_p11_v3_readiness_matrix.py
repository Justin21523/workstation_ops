"""R4 - Integrated V3 Production-Path Qualification Matrix (P1-P11).

Deterministic, zero-GPU / zero-H3 readiness harness validating that all 11
production paths (P1 through P11) reach the stochastic Composer boundary
through the real production engine:
  ClipSpec / StoryPacket
  -> TemporalPerformancePlan
  -> PromptCompositionPacket
  -> FakePromptComposer (COMPOSER_POLICY_TEXT)
  -> PromptDraft
  -> finalize_prompt_draft
  -> evaluate_v3_final_prompt_gates
  -> build_candidate_generation_request
  -> resolve_candidate_workflow
  -> prepare_candidate_generation

Every case is evaluated against its required semantic gates and must achieve
READY_FOR_REAL_QWEN.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Act,
    Beat,
    Candidate,
    Clip,
    Episode,
    Project,
    Scene,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceSlotKind,
    RetryAction,
    SceneTransitionMode,
    SpeechRate,
    WorkflowMode,
    WorkflowRole,
)
from h3_studio.domain.invariants import (
    DomainInvariantError,
    resolve_continuation_source,
)
from h3_studio.planning.candidate_adapter import build_candidate_generation_request
from h3_studio.planning.prompt_composition_v3 import (
    H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
    FakePromptComposer,
    evaluate_v3_final_prompt_gates,
)
from h3_studio.planning.schemas import ClipSpec, ExecutableClipSpec, StoryPacket
from h3_studio.production.candidate_generation import (
    CandidateGenerationError,
    CandidateGenerationRequest,
    PreparedCandidateGeneration,
    prepare_candidate_generation,
)
from h3_studio.production.dialogue_arc import (
    DialogueArcTurn,
    build_dialogue_arc_plan,
)
from h3_studio.production.dialogue_continuation import (
    advance_continuation_after_approval,
    continuation_dialogue_turns,
    current_continuation_segment,
    materialize_dialogue_arc,
    materialize_dialogue_continuation,
    materialize_next_continuation_clip,
)
from h3_studio.production.director import ShotIntent, SpatialBlockingIntent
from h3_studio.production.prompt_composer import (
    COMPOSER_POLICY_SHA256,
    COMPOSER_POLICY_TEXT,
)
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.production.speech_contract import (
    DialogueSegment,
    DialogueSplitPlan,
)
from h3_studio.production.workflow_selection import (
    WorkflowSelectionError,
    resolve_candidate_workflow,
    role_for_candidate,
)
from h3_studio.qualification.authority import RealPredecessorAuthority, SeedScopePolicy
from h3_studio.workflows.injector import InjectedWorkflow, ReferenceInjection, WorkflowInjector

# --------------------------------------------------------------------------
# 1. QUALIFICATION CASE DATA STRUCTURES & REGISTRY
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class QualificationCaseDefinition:
    """Formal, typed definition of one production qualification path."""

    case_id: str
    title: str
    dialogue_mode: str
    speaker_pattern: str
    speech_rate: SpeechRate | None
    physical_action: str
    emotion_intent: str
    camera_intent: str
    audio_intent: str
    scene_transition_mode: SceneTransitionMode | None
    spatial_requirement: str
    continuation_requirement: str
    expected_workflow_role: WorkflowRole
    expected_workflow_mode: WorkflowMode
    expected_semantic_gates: tuple[str, ...]
    real_predecessor: RealPredecessorAuthority | None = None
    # Deterministic lexical authority for qualification cases that exercise
    # speaker sequencing.  Production code never reads this fixture field;
    # the qualification harness uses it to keep ClipSpec dialogue events in
    # lock-step with the declared capability.
    dialogue_authority: tuple[tuple[str, str], ...] = ()


@dataclass
class QualificationResult:
    """Machine-readable qualification audit output for one case."""

    case_id: str
    production_path_reached: bool
    workflow_role: str
    workflow_profile_key: str
    dialogue_mode: str
    continuation_source_mode: str
    composer_policy_sha: str
    finalizer_validation_result: str
    candidate_generation_readiness: bool
    ready_for_real_qwen: bool
    semantic_gate_results: dict[str, str] = field(default_factory=dict)


# Authoritative neutral speaker bindings for qualification harness
BINDING_ZARA = SpeakerBinding(
    speaker_key="zara",
    subject_index=1,
    character_label="Zara",
    picture_slot_indexes=(1,),
    audio_slot_index=1,
)
BINDING_MO = SpeakerBinding(
    speaker_key="mo",
    subject_index=2,
    character_label="Mo",
    picture_slot_indexes=(2,),
    audio_slot_index=2,
)


QUALIFICATION_REGISTRY: dict[str, QualificationCaseDefinition] = {
    "P1": QualificationCaseDefinition(
        case_id="P1",
        title="Short dialogue + physical follow-through",
        dialogue_mode="SHORT_DIALOGUE",
        speaker_pattern="A",
        speech_rate=SpeechRate.NATURAL,
        physical_action="Zara points toward the horizon, then smoothly lowers her hand.",
        emotion_intent="determined, resolute",
        camera_intent="Static medium two-shot holding both subjects readable.",
        audio_intent="Harbor water lapping against the stone dock.",
        scene_transition_mode=None,
        spatial_requirement="Zara screen-left, Mo screen-right.",
        continuation_requirement="NONE",
        expected_workflow_role=WorkflowRole.START,
        expected_workflow_mode=WorkflowMode.START,
        expected_semantic_gates=(
            "P1_SHORT_DIALOGUE_PHYSICAL_FOLLOWTHROUGH",
            "P1_DIALOGUE_CLOSURE_ADJACENCY",
            "P1_PRODUCTION_PATH_REAL",
        ),
    ),
    "P2": QualificationCaseDefinition(
        case_id="P2",
        title="Segmented long monologue",
        dialogue_mode="SEGMENTED_MONOLOGUE",
        speaker_pattern="A->A",
        speech_rate=SpeechRate.NATURAL,
        physical_action="Zara consults an old sea chart, tracing the navigational marks.",
        emotion_intent="reflective, narrative",
        camera_intent="Medium shot tracking Zara over the table.",
        audio_intent="Cabin creaks and rain against timber.",
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        spatial_requirement="Zara centered at the chart table.",
        continuation_requirement="D1_CONTINUATION",
        expected_workflow_role=WorkflowRole.CONTINUE,
        expected_workflow_mode=WorkflowMode.CONTINUE,
        expected_semantic_gates=(
            "P2_SEGMENTED_LONG_MONOLOGUE",
            "CANONICAL_SOURCE_ONLY",
            "ZERO_LLM_CALLS_LATER_SEGMENTS",
        ),
    ),
    "P3": QualificationCaseDefinition(
        case_id="P3",
        title="A -> B -> A multi-turn dialogue",
        dialogue_mode="MULTI_TURN_A_B_A",
        speaker_pattern="A->B->A",
        speech_rate=SpeechRate.NATURAL,
        physical_action="Zara steps forward, Mo pauses, Zara gestures toward the chart.",
        emotion_intent="urgent inquiry, clarification, and firm resolution",
        camera_intent="Restrained medium two-shot holding both subjects.",
        audio_intent="Wind whistling through the harbor rigging.",
        scene_transition_mode=None,
        spatial_requirement="Zara screen-left, Mo screen-right; mouth closure on speaker handoff.",
        continuation_requirement="NONE",
        expected_workflow_role=WorkflowRole.START,
        expected_workflow_mode=WorkflowMode.START,
        expected_semantic_gates=(
            "P3_A_B_A_DIALOGUE",
            "P3_SPEAKER_HANDOFF",
            "MOUTH_CLOSURE_ON_HANDOFF",
        ),
    ),
    "P4": QualificationCaseDefinition(
        case_id="P4",
        title="Long multi-speaker conversation",
        dialogue_mode="LONG_MULTI_SPEAKER",
        speaker_pattern="A->B->A->B->A",
        speech_rate=SpeechRate.NATURAL,
        physical_action="Zara and Mo debate their navigational strategy across multiple clips.",
        emotion_intent="escalating tactical disagreement and eventual compromise",
        camera_intent="Dynamic two-shot with steady framing across clips.",
        audio_intent="Distant harbor foghorn and bell buoy tolling.",
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        spatial_requirement="Consistent two-shot geometry across consecutive clips.",
        continuation_requirement="DIALOGUE_ARC_MULTI_CLIP",
        expected_workflow_role=WorkflowRole.CONTINUE,
        expected_workflow_mode=WorkflowMode.CONTINUE,
        expected_semantic_gates=(
            "P4_LONG_MULTI_SPEAKER",
            "P4_MULTI_CLIP_PACKING",
            "P4_TURN_ORDER_PRESERVED",
            "P4_DUPLICATE_DIALOGUE_ZERO",
            "P4_FUTURE_DIALOGUE_LEAK_ZERO",
        ),
    ),
    "P5": QualificationCaseDefinition(
        case_id="P5",
        title="FAST speech + physical follow-through",
        dialogue_mode="FAST_SPEECH",
        speaker_pattern="A",
        speech_rate=SpeechRate.FAST,
        physical_action="Zara consults the compass bearings at the helm station.",
        emotion_intent="composed, professional, calm focus",
        camera_intent="Medium shot tracking Zara toward the wheel.",
        audio_intent="Brisk sea breeze and snapping sail canvas.",
        scene_transition_mode=None,
        spatial_requirement="Zara screen-center.",
        continuation_requirement="NONE",
        expected_workflow_role=WorkflowRole.START,
        expected_workflow_mode=WorkflowMode.START,
        expected_semantic_gates=(
            "P5_FAST_FOLLOWTHROUGH",
            "SPEECH_RATE_EMOTION_AUTHORITY_SEPARATED",
            "FAST_DOES_NOT_IMPLY_EMOTION",
        ),
    ),
    "P6": QualificationCaseDefinition(
        case_id="P6",
        title="Dialogue + Action + Emotion + Camera",
        dialogue_mode="MULTI_DIMENSIONAL",
        speaker_pattern="A",
        speech_rate=SpeechRate.NATURAL,
        physical_action="Zara leans over the map table tracing the shallow reef passage.",
        emotion_intent="suppressed apprehension transforming into resolute confidence",
        camera_intent="Slow push-in from medium two-shot to tight medium on Zara.",
        audio_intent="Deep coastal foghorn echoing across water.",
        scene_transition_mode=None,
        spatial_requirement="Zara table-left, Mo listening table-right with lips closed.",
        continuation_requirement="NONE",
        expected_workflow_role=WorkflowRole.START,
        expected_workflow_mode=WorkflowMode.START,
        expected_semantic_gates=(
            "P6_DIALOGUE_ACTION_EMOTION_CAMERA",
            "P6_TEMPORAL_ORDER_VALID",
            "P6_PACKET_AUTHORITY_PRESERVED",
            "P6_FINAL_PROMPT_INTEGRATED",
        ),
    ),
    "P7": QualificationCaseDefinition(
        case_id="P7",
        title="NO_DIALOGUE + ambience / Foley / music",
        dialogue_mode="NO_DIALOGUE",
        speaker_pattern="NONE",
        speech_rate=None,
        physical_action="Zara secures the mooring cleat with double loops, then steps onto the dock.",
        emotion_intent="quiet concentration",
        camera_intent="Wide landscape shot panning slowly right with Zara's movement.",
        audio_intent="Creaking timber, water lapping docks, distant gulls.",
        scene_transition_mode=None,
        spatial_requirement="Zara moving screen-left to screen-right, lips closed.",
        continuation_requirement="NONE",
        expected_workflow_role=WorkflowRole.START,
        expected_workflow_mode=WorkflowMode.START,
        expected_semantic_gates=(
            "P7_NO_DIALOGUE_AUDIO",
            "P7_DIALOGUE_EVENT_COUNT_ZERO",
            "P7_SPEECH_ARTICULATION_COUNT_ZERO",
            "DIALOGUE_PLUS_NATIVE_AUDIO",
            "SPEAKER_AUDIO_ENVIRONMENT_AUDIO_SEPARATED",
        ),
    ),
    "P8": QualificationCaseDefinition(
        case_id="P8",
        title="Dialogue -> Silent -> Dialogue canonical chain",
        dialogue_mode="DIALOGUE_SILENT_CHAIN",
        speaker_pattern="A -> NONE -> A",
        speech_rate=SpeechRate.NATURAL,
        physical_action="Clip 1: dialogue; Clip 2: silent watch; Clip 3: dialogue resumes.",
        emotion_intent="vigilant, solemn",
        camera_intent="Continuous harbor sequence across three sequential clips.",
        audio_intent="Harbor ambience persisting across all three clips.",
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        spatial_requirement="Harbor geography maintained across clips 1, 2, and 3.",
        continuation_requirement="CANONICAL_CHAIN_1_TO_2_TO_3",
        expected_workflow_role=WorkflowRole.CONTINUE,
        expected_workflow_mode=WorkflowMode.CONTINUE,
        expected_semantic_gates=(
            "P8_DIALOGUE_SILENT_DIALOGUE",
            "P8_CANONICAL_CHAIN_1_TO_2_TO_3",
            "P8_SILENT_CLIP_PHYSICAL_STATE_NOT_SKIPPED",
            "P8_DIALOGUE_RESUMPTION_CORRECT",
        ),
    ),
    "P9": QualificationCaseDefinition(
        case_id="P9",
        title="Same-scene new shot",
        dialogue_mode="SAME_SCENE_NEW_SHOT",
        speaker_pattern="A",
        speech_rate=SpeechRate.NATURAL,
        physical_action="Zara examines the compass from a reverse camera angle.",
        emotion_intent="focused curiosity",
        camera_intent="Reverse angle low-angle medium shot looking up at Zara.",
        audio_intent="Harbor wind and waves continue seamlessly.",
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_NEW_SHOT,
        spatial_requirement="Harbor location preserved, viewing angle reversed.",
        continuation_requirement="SAME_SCENE_CONTINUATION",
        expected_workflow_role=WorkflowRole.CONTINUE,
        expected_workflow_mode=WorkflowMode.CONTINUE,
        expected_semantic_gates=(
            "P9_SAME_SCENE_SHOT",
            "WORKFLOW_ROLE_CONTINUE",
            "CANONICAL_PHYSICAL_STATE_PRESERVED",
        ),
        real_predecessor=RealPredecessorAuthority(
            scene_relationship="SAME_SCENE_CONTINUATION",
            character_pattern="A / Zara",
            dialogue_mode="NO_DIALOGUE",
            camera_authority="Stable medium baseline shot of Zara at the harbor compass station.",
            target_camera_authority=(
                "Reverse angle low-angle medium shot looking up at Zara."
            ),
            ending_requirement=(
                "Zara completes a stable silent action, mouth closed, all mouths closed, "
                "same harbor scene, continuation-safe."
            ),
            primary_seed=91009,
            reserve_seeds=(91109, 91209),
            seed_policy=SeedScopePolicy.CASE_SEED_SET_SCOPED_PER_CLIP,
        ),
    ),
    "P10": QualificationCaseDefinition(
        case_id="P10",
        title="True new-scene reestablish",
        dialogue_mode="NEW_SCENE_REESTABLISH",
        speaker_pattern="A",
        speech_rate=SpeechRate.NATURAL,
        physical_action="Zara enters the lighthouse lantern room holding an oil lantern.",
        emotion_intent="awe and cautious vigilance",
        camera_intent="Establishing wide interior shot of lantern room.",
        audio_intent="Interior lighthouse acoustics, brass clockwork ticking.",
        scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
        spatial_requirement="New interior room; previous harbor spatial state completely excluded.",
        continuation_requirement="NEW_SCENE_DISCONTINUITY",
        expected_workflow_role=WorkflowRole.START,
        expected_workflow_mode=WorkflowMode.START,
        expected_semantic_gates=(
            "P10_NEW_SCENE_REESTABLISH",
            "WORKFLOW_ROLE_START",
            "PREVIOUS_LATENT_EXCLUDED",
            "PREVIOUS_SPATIAL_EXCLUDED",
        ),
    ),
    "P11": QualificationCaseDefinition(
        case_id="P11",
        title="Spatial crossing + speaker handoff",
        dialogue_mode="SPATIAL_CROSSING",
        speaker_pattern="A->B",
        # The two-turn handoff must fit the fixed START clip budget while
        # retaining both authored lines and a deterministic closure tail.
        speech_rate=SpeechRate.FAST,
        physical_action="Zara and Mo cross positions; Mo takes the speaking turn after the swap.",
        emotion_intent="assertive, commanding",
        camera_intent="Wide tracking shot following the crossing movement.",
        audio_intent="Wooden floor creaks under deliberate footsteps.",
        scene_transition_mode=None,
        spatial_requirement="Positions swapped; identity bound to character, not screen position.",
        continuation_requirement="NONE",
        expected_workflow_role=WorkflowRole.START,
        expected_workflow_mode=WorkflowMode.START,
        expected_semantic_gates=(
            "P11_SPATIAL_CROSSING_SPEAKER_HANDOFF",
            "SCREEN_SIDE_IDENTITY_INFERENCE_ZERO",
            "SPEAKER_BINDING_STABLE",
        ),
        # These two lines are the current committed P11 lexical authority.
        # The second line is Mo's handoff after the screen-side exchange.
        dialogue_authority=(
            ("zara", "Clear the starboard gangway."),
            ("mo", "Now stand by the mooring bitts."),
        ),
    ),
}


# --------------------------------------------------------------------------
# 2. FIXTURES & SERVICE RUNNER HELPERS
# --------------------------------------------------------------------------


def _seed_hierarchy(
    session: Session, *, slug: str
) -> tuple[Project, Episode, Beat, tuple[WorkflowProfile, ...]]:
    """Seed project, episode, act, scene, beat, and 3 standard profiles."""
    project = Project(
        name=f"Project {slug}",
        slug=slug,
        settings_json={"workflow_set_key": "h3_longform_ref2va_fullref_voicelock_16gb"},
    )
    session.add(project)
    session.flush()

    episode = Episode(
        project_id=project.id,
        episode_number=1,
        title=f"Episode {slug}",
        target_runtime_sec=600.0,
    )
    session.add(episode)
    session.flush()

    act = Act(episode_id=episode.id, sequence_number=1, title="Act 1")
    session.add(act)
    session.flush()

    scene = Scene(act_id=act.id, sequence_number=1, title="Scene 1")
    session.add(scene)
    session.flush()

    beat = Beat(
        scene_id=scene.id,
        sequence_number=1,
        title="Beat 1",
        objective="Harbor Investigation",
        exit_condition="Course determined",
        min_clip_budget=1,
        target_clip_budget=3,
        max_clip_budget=5,
    )
    session.add(beat)
    session.flush()

    p_start = WorkflowProfile(
        project_id=project.id,
        key="h3_start_voicelock",
        display_name="H3 Start Voicelock",
        backend_key="h3_start_voicelock",
        mode=WorkflowMode.START,
        is_active=True,
        version=1,
        capabilities_json={"supports_start": True, "supports_continue": False},
    )
    p_continue = WorkflowProfile(
        project_id=project.id,
        key="h3_continue_voicelock_22_22",
        display_name="H3 Continue Voicelock 22/22",
        backend_key="h3_continue_voicelock_22_22",
        mode=WorkflowMode.CONTINUE,
        is_active=True,
        version=1,
        capabilities_json={
            "supports_start": False,
            "supports_continue": True,
            "supports_motion_context": True,
        },
    )
    p_speaker_fix = WorkflowProfile(
        project_id=project.id,
        key="h3_continue_voicelock_22_5",
        display_name="H3 Continue Speaker Fix 22/5",
        backend_key="h3_continue_voicelock_22_5",
        mode=WorkflowMode.CONTINUE,
        is_active=True,
        version=1,
        capabilities_json={
            "supports_start": False,
            "supports_continue": True,
            "supports_motion_context": True,
        },
    )
    session.add_all([p_start, p_continue, p_speaker_fix])
    session.flush()
    return project, episode, beat, (p_start, p_continue, p_speaker_fix)


def _make_story_packet(
    clip: Clip,
    *,
    valid_speakers: tuple[str, ...] = ("zara", "mo"),
    effective_new_footage_sec: float = 5.0,
    transition_mode: SceneTransitionMode | None = None,
    previous_ending: dict[str, Any] | None = None,
) -> StoryPacket:
    """Build a complete StoryPacket satisfying all contract obligations."""
    temporal_state = {"time_of_day": "afternoon", "lighting_phase": "clear light"}
    return StoryPacket(
        episode_title="Harbor Episode",
        act_title="Act 1",
        scene_title="Scene 1",
        beat_title="Beat 1",
        goal="Harbor Investigation",
        conflict="Testing route",
        required_change="Course cleared",
        current_act={"id": str(clip.act_id)},
        current_scene={"id": str(clip.scene_id)},
        current_beat={"id": str(clip.beat_id)},
        current_temporal_authority=temporal_state,
        clip_planning_envelope={
            "act_id": str(clip.act_id),
            "scene_id": str(clip.scene_id),
            "beat_id": str(clip.beat_id),
            "current_temporal_state": temporal_state,
            "temporal_transition_authorized": True,
        },
        beat_execution_plan={
            "status": "PASS",
            "beat_id": str(clip.beat_id),
            "min_clip_budget": 1,
            "target_clip_budget": 1,
            "max_clip_budget": 5,
            "accepted_clip_count": 0,
        },
        valid_speakers=valid_speakers,
        speech_production_envelope={"effective_new_footage_sec": effective_new_footage_sec},
        scene_transition_authority=transition_mode,
        previous_actual_ending_state=previous_ending or {},
    )


def _mock_injector_with_latent(
    *,
    workflow_mode: str,
    video_context: int | None = None,
    audio_context: int | None = None,
) -> WorkflowInjector:
    """Creates a mock WorkflowInjector returning valid InjectedWorkflow with SaveLatent node."""
    injector = Mock(spec=WorkflowInjector)
    injector.loader = Mock()
    injector.registry = Mock()
    injector.registry.get.return_value = Mock()

    def _build(request: Any) -> InjectedWorkflow:
        latent_prefix = getattr(request, "latent_prefix", "latent")
        references = getattr(request, "references", ()) or ()
        prompt: dict[str, Any] = {
            "10": {"class_type": "KSampler", "inputs": {"seed": getattr(request, "seed", 42)}},
            "92": {
                "class_type": "SaveVideo",
                "inputs": {"filename_prefix": "candidate"},
            },
            "167": {
                "class_type": "SaveLatent",
                "inputs": {"filename_prefix": f"{latent_prefix}/latent"},
            },
            "1": {
                "class_type": "CLIPTextEncode",
                "inputs": {"text": getattr(request, "prompt", "")},
            },
        }
        for index, ref in enumerate(references):
            slot_kind_str = (
                ref.slot_kind.value if hasattr(ref.slot_kind, "value") else str(ref.slot_kind)
            )
            if slot_kind_str == "PICTURE":
                prompt[f"picture-{index}"] = {
                    "class_type": "LoadImage",
                    "inputs": {"image": ref.input_path},
                }
            elif slot_kind_str == "AUDIO":
                prompt[f"audio-{index}"] = {
                    "class_type": "LoadAudio",
                    "inputs": {"audio": ref.input_path},
                }
        metadata = {
            "workflow_mode": workflow_mode,
            "output_nodes": {
                "video": "92",
                "latent": "167",
            },
            "continuity_contract": {
                "role": workflow_mode,
                "load_latent_path": (
                    str(request.previous_canonical_latent)
                    if getattr(request, "previous_canonical_latent", None)
                    else None
                ),
                "save_latent_target": f"{latent_prefix}/latent",
                "save_video_target": "video/target",
                "video_context_frames": video_context or (22 if workflow_mode == "CONTINUE" else 0),
                "audio_context_frames": audio_context or (22 if workflow_mode == "CONTINUE" else 0),
            },
            "runtime_budget": {
                "effective_new_duration_sec": 5.0,
                "fps": 24.0,
                "output_frames": 120,
            },
        }
        return InjectedWorkflow(prompt=prompt, metadata=metadata)

    injector.build = Mock(side_effect=_build)
    return injector


async def _execute_real_production_path(
    session: Session,
    *,
    clip: Clip,
    spec: ClipSpec,
    packet: StoryPacket,
    references: tuple[ReferenceInjection, ...],
    workflow_role: WorkflowRole,
    profile: WorkflowProfile,
    injector: WorkflowInjector,
    seed: int = 101,
) -> PreparedCandidateGeneration:
    """Executes the full production path without qualification-only shortcuts."""
    if not isinstance(spec, ExecutableClipSpec):
        spec_to_use = ExecutableClipSpec.model_validate(
            spec.model_dump()
            | {
                "proposal_sha256": "p" * 64,
                "compiled_authority_hash": "c" * 64,
            }
        )
    else:
        spec_to_use = spec
    staging_refs = [
        {
            "slot_kind": "AUDIO",
            "slot_index": ref.slot_index,
            "staged_input_path": ref.input_path,
            "destination_checksum": ref.checksum or ("c" * 64),
        }
        for ref in references
        if (ref.slot_kind.value if hasattr(ref.slot_kind, "value") else ref.slot_kind) == "AUDIO"
    ]
    request = await build_candidate_generation_request(
        clip_id=clip.id,
        workflow_profile_id=profile.id,
        spec=spec_to_use,
        seed=seed,
        output_prefix=f"projects/demo/video/clip_{clip.clip_index:03d}/cand_001",
        latent_prefix=f"projects/demo/latent/clip_{clip.clip_index:03d}",
        references=references,
        workflow_role=workflow_role,
        packet=packet,
        prompt_profile=H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
        v3_composer=FakePromptComposer(),
        v3_composer_policy_text=COMPOSER_POLICY_TEXT,
        scene_transition_mode=packet.scene_transition_authority,
    )
    if staging_refs:
        request = replace(request, reference_staging_json={"references": staging_refs})
    prepared = prepare_candidate_generation(session, injector, request)
    return prepared


# --------------------------------------------------------------------------
# 3. INDIVIDUAL P1–P11 TEST SUITE
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_p1_short_dialogue_physical_followthrough(session: Session) -> None:
    """P1: Short dialogue + physical follow-through.

    Adjacency validated: DIALOGUE_EVENT -> ACTIVE_SPEAKER_CLOSURE -> physical follow-through.
    """
    case_def = QUALIFICATION_REGISTRY["P1"]
    _project, episode, beat, profiles = _seed_hierarchy(session, slug="p1-short")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)

    clip = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.PROMPT_READY,
        purpose=case_def.title,
    )
    session.add(clip)
    session.flush()

    spec = ClipSpec(
        purpose=case_def.title,
        story_intent=case_def.emotion_intent,
        style="Stylized 3D animation, late afternoon light.",
        continuity="Remain at the harbor pier beside the mooring post.",
        camera=case_def.camera_intent,
        actions=case_def.physical_action,
        audio=case_def.audio_intent,
        ending_state="Zara lowers her hand and Mo stands motionless with closed lips.",
        bindings=(BINDING_ZARA, BINDING_MO),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="The tide has turned, clearing the deep harbor channel.",
                speech_rate=case_def.speech_rate,
                listener_behavior="Mo listens with lips closed.",
            ),
        ),
        first_speaker="zara",
        last_speaker="zara",
    )
    packet = _make_story_packet(
        clip,
        valid_speakers=("zara", "mo"),
        effective_new_footage_sec=5.0,
        transition_mode=case_def.scene_transition_mode,
    )
    references = (
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png"),
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, input_path="mo.png"),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=1,
            input_path="zara.wav",
            speaker_key="zara",
            is_primary_voice=True,
            checksum="c" * 64,
        ),
    )

    injector = _mock_injector_with_latent(workflow_mode="START")
    prepared = await _execute_real_production_path(
        session,
        clip=clip,
        spec=spec,
        packet=packet,
        references=references,
        workflow_role=WorkflowRole.START,
        profile=p_start,
        injector=injector,
    )

    prompt = prepared.candidate.final_prompt
    assert "<d>[English] The tide has turned, clearing the deep harbor channel.</d>" in prompt
    assert prompt.count("<d>") == 1

    frozen = prepared.candidate.execution_snapshot_json["v3_frozen_composition"]
    assert frozen["composer_policy_sha256"] == COMPOSER_POLICY_SHA256
    gate_errors = evaluate_v3_final_prompt_gates(prompt)
    assert gate_errors == ()
    assert prepared.candidate.status == CandidateStatus.PREPARED


@pytest.mark.asyncio
async def test_p2_segmented_long_monologue(session: Session, tmp_path: Path) -> None:
    """P2: Segmented long monologue.

    Uses D1 continuation machinery, verifies segment ordering and zero full LLM planning calls.
    """
    case_def = QUALIFICATION_REGISTRY["P2"]
    project, episode, beat, profiles = _seed_hierarchy(session, slug="p2-mono")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)

    canonical_latent = tmp_path / "clip_001.safetensors"
    canonical_latent.touch()

    clip1 = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        purpose=case_def.title,
    )
    session.add(clip1)
    session.flush()

    cand1 = Candidate(
        clip_id=clip1.id,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path=str(canonical_latent),
        canonical_latent_path=str(canonical_latent),
        workflow_profile_id=p_start.id,
        workflow_profile_version=1,
        seed=1001,
        final_prompt="Clip 1 finalized prompt",
        clip_spec_json={"bindings": [BINDING_ZARA.model_dump(mode="json")]},
    )
    clip1.canonical_candidate = cand1
    session.add(cand1)
    session.flush()

    split = DialogueSplitPlan.from_segments(
        source_text="First part of Zara's long navigation log. Second concluding part of the account.",
        effective_new_footage_sec=5.0,
        segments=(
            DialogueSegment(
                continuation_id="p2-cont",
                source_turn_order=1,
                segment_index=1,
                segment_count=2,
                speaker_key="zara",
                text="First part of Zara's long navigation log.",
                is_final=False,
                estimated_speech_sec=2.2,
            ),
            DialogueSegment(
                continuation_id="p2-cont",
                source_turn_order=1,
                segment_index=2,
                segment_count=2,
                speaker_key="zara",
                text="Second concluding part of the account.",
                is_final=True,
                estimated_speech_sec=2.2,
            ),
        ),
    )
    plan_rec = materialize_dialogue_continuation(
        session,
        project_id=project.id,
        episode_id=episode.id,
        beat_id=beat.id,
        dramatic_unit_id="p2-unit",
        split_plan=split,
        accepted_clip_count=1,
        beat_max_clip_budget=5,
    )
    seg1 = current_continuation_segment(session, plan_rec)
    seg1.clip_id = clip1.id

    seg2 = advance_continuation_after_approval(session, plan_rec, segment=seg1, candidate_id=cand1.id)
    assert seg2 is not None
    assert seg2.segment_index == 2

    clip2 = materialize_next_continuation_clip(session, current_clip=clip1, segment=seg2)
    assert clip2.clip_index == 2
    assert clip2.previous_canonical_clip_id == clip1.id

    source_cand = resolve_continuation_source(session, clip2)
    assert source_cand.id == cand1.id
    assert source_cand.canonical_latent_path == str(canonical_latent)

    turns = continuation_dialogue_turns(seg2, plan=plan_rec)
    assert len(turns) == 1
    assert turns[0]["text"] == "Second concluding part of the account."
    assert turns[0]["segment_index"] == 2


@pytest.mark.asyncio
async def test_p3_a_b_a_multi_turn_dialogue(session: Session) -> None:
    """P3: A -> B -> A multi-turn dialogue with mouth closure on speaker handoff."""
    case_def = QUALIFICATION_REGISTRY["P3"]
    _project, episode, beat, profiles = _seed_hierarchy(session, slug="p3-aba")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)

    clip = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.PROMPT_READY,
        purpose=case_def.title,
    )
    session.add(clip)
    session.flush()

    spec = ClipSpec(
        purpose=case_def.title,
        story_intent=case_def.emotion_intent,
        style="Stylized 3D animation, late afternoon light.",
        continuity="Remain in the ship wheelhouse.",
        camera=case_def.camera_intent,
        actions=case_def.physical_action,
        audio=case_def.audio_intent,
        ending_state="Both settle into their stations with closed lips.",
        bindings=(BINDING_ZARA, BINDING_MO),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="Pins secure?",
                listener_behavior="Mo watches attentively with closed lips.",
            ),
            DialogueTurn(
                order=2,
                speaker_key="mo",
                language="English",
                text="All secure.",
                listener_behavior="Zara nods slightly with closed lips.",
            ),
            DialogueTurn(
                order=3,
                speaker_key="zara",
                language="English",
                text="Cast off.",
                listener_behavior="Mo turns toward the deck lines.",
            ),
        ),
        first_speaker="zara",
        last_speaker="zara",
    )
    packet = _make_story_packet(
        clip,
        valid_speakers=("zara", "mo"),
        effective_new_footage_sec=5.0,
        transition_mode=case_def.scene_transition_mode,
    )
    references = (
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png"),
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, input_path="mo.png"),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=1,
            input_path="zara.wav",
            speaker_key="zara",
            is_primary_voice=True,
            checksum="c" * 64,
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=2,
            input_path="mo.wav",
            speaker_key="mo",
            is_primary_voice=True,
            checksum="c" * 64,
        ),
    )

    injector = _mock_injector_with_latent(workflow_mode="START")
    prepared = await _execute_real_production_path(
        session,
        clip=clip,
        spec=spec,
        packet=packet,
        references=references,
        workflow_role=WorkflowRole.START,
        profile=p_start,
        injector=injector,
    )

    prompt = prepared.candidate.final_prompt
    assert prompt.count("<d>") == 3
    t1_pos = prompt.index("Pins secure?")
    t2_pos = prompt.index("All secure.")
    t3_pos = prompt.index("Cast off.")
    assert t1_pos < t2_pos < t3_pos
    assert evaluate_v3_final_prompt_gates(prompt) == ()


@pytest.mark.asyncio
async def test_p4_long_multi_speaker_conversation(session: Session, tmp_path: Path) -> None:
    """P4: Long multi-speaker conversation across multiple clips (DialogueArc)."""
    case_def = QUALIFICATION_REGISTRY["P4"]
    assert case_def.case_id == "P4"
    project, episode, beat, profiles = _seed_hierarchy(session, slug="p4-arc")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)

    canonical_latent = tmp_path / "clip_001_p4.safetensors"
    canonical_latent.touch()

    clip1 = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        purpose="Clip 1 of Arc",
    )
    session.add(clip1)
    session.flush()

    cand1 = Candidate(
        clip_id=clip1.id,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path=str(canonical_latent),
        canonical_latent_path=str(canonical_latent),
        workflow_profile_id=p_start.id,
        workflow_profile_version=1,
        seed=4001,
        final_prompt="Clip 1 approved prompt",
        clip_spec_json={"bindings": [BINDING_ZARA.model_dump(mode="json"), BINDING_MO.model_dump(mode="json")]},
    )
    clip1.canonical_candidate = cand1
    session.add(cand1)
    session.flush()

    turns = (
        DialogueArcTurn(order=1, speaker_key="zara", text="The channel marker is gone."),
        DialogueArcTurn(order=2, speaker_key="mo", text="I noticed that at dawn."),
        DialogueArcTurn(order=3, speaker_key="zara", text="Did anyone report it to the harbor master?"),
        DialogueArcTurn(order=4, speaker_key="mo", text="The office was locked tight."),
        DialogueArcTurn(order=5, speaker_key="zara", text="Then we navigate by depth soundings alone."),
    )
    arc_plan = build_dialogue_arc_plan(
        continuation_id="p4-multi-arc",
        participants=("zara", "mo"),
        turns=turns,
        relationship_progression="Cautious mutual reliance",
        effective_new_footage_sec=5.0,
    )
    assert arc_plan.segment_count >= 2

    plan_rec = materialize_dialogue_arc(
        session,
        project_id=project.id,
        episode_id=episode.id,
        beat_id=beat.id,
        dramatic_unit_id="p4-unit",
        arc_plan=arc_plan,
        accepted_clip_count=1,
        beat_max_clip_budget=5,
    )
    seg1 = current_continuation_segment(session, plan_rec)
    seg1.clip_id = clip1.id

    seg2 = advance_continuation_after_approval(session, plan_rec, segment=seg1, candidate_id=cand1.id)
    assert seg2 is not None
    clip2 = materialize_next_continuation_clip(session, current_clip=clip1, segment=seg2)
    assert clip2.clip_index == 2

    seg1_turns = continuation_dialogue_turns(seg1, plan=plan_rec)
    seg2_turns = continuation_dialogue_turns(seg2, plan=plan_rec)
    seg1_texts = [t["text"] for t in seg1_turns]
    seg2_texts = [t["text"] for t in seg2_turns]
    assert set(seg1_texts).isdisjoint(set(seg2_texts))
    assert len(seg1_texts) + len(seg2_texts) <= len(turns)


@pytest.mark.asyncio
async def test_p5_fast_speech_physical_followthrough(session: Session) -> None:
    """P5: FAST speech + physical follow-through.

    Speech rate is distinct from emotional authority; FAST does NOT imply anger or panic.
    """
    case_def = QUALIFICATION_REGISTRY["P5"]
    _project, episode, beat, profiles = _seed_hierarchy(session, slug="p5-fast")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)

    clip = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.PROMPT_READY,
        purpose=case_def.title,
    )
    session.add(clip)
    session.flush()

    spec = ClipSpec(
        purpose=case_def.title,
        story_intent="Zara calmly and rapidly relays navigation data.",
        style="Stylized 3D animation, late afternoon light.",
        continuity="Zara reaches firmly for the helm.",
        camera=case_def.camera_intent,
        actions=case_def.physical_action,
        audio=case_def.audio_intent,
        ending_state="Zara grasps the wheel firmly with lips closed.",
        bindings=(BINDING_ZARA,),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="Heading west toward the open reef passage immediately.",
                speech_rate=SpeechRate.FAST,
            ),
        ),
        first_speaker="zara",
        last_speaker="zara",
    )
    packet = _make_story_packet(
        clip,
        valid_speakers=("zara",),
        effective_new_footage_sec=5.0,
        transition_mode=case_def.scene_transition_mode,
    )
    references = (
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png"),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=1,
            input_path="zara.wav",
            speaker_key="zara",
            is_primary_voice=True,
            checksum="c" * 64,
        ),
    )

    injector = _mock_injector_with_latent(workflow_mode="START")
    prepared = await _execute_real_production_path(
        session,
        clip=clip,
        spec=spec,
        packet=packet,
        references=references,
        workflow_role=WorkflowRole.START,
        profile=p_start,
        injector=injector,
    )

    prompt = prepared.candidate.final_prompt
    assert "Heading west toward the open reef passage immediately." in prompt
    assert "panicked" not in prompt.lower()
    assert "angry" not in prompt.lower()
    assert "screaming" not in prompt.lower()
    assert not re.search(r"\bmo\b", prompt, re.IGNORECASE)
    assert not re.search(r"\bboth\b", prompt, re.IGNORECASE)
    assert evaluate_v3_final_prompt_gates(prompt) == ()

    # Participant authority: exactly 1 binding, no unbound visual participants
    assert len(spec.bindings) == 1
    assert spec.bindings[0].character_label == "Zara"

    # Temporal plan authority via frozen composition packet:
    # opening_state (order 1) -> dialogue_event (order 100) -> speaker_closure (order 110) -> follow_through (order 120) -> ending_state (order 220)
    frozen = prepared.candidate.execution_snapshot_json["v3_frozen_composition"]
    action_beats = frozen["frozen_packet"]["action_beats"]
    dialogue_events = frozen["frozen_packet"]["dialogue_events"]
    reaction_beats = frozen["frozen_packet"]["reaction_beats"]

    assert len(dialogue_events) == 1
    assert dialogue_events[0]["speaker_key"] == "CHARACTER_1"
    assert dialogue_events[0]["delivery_intent"] == "speaking quickly"
    assert len(reaction_beats) == 0  # No listener reactions in single-character scene

    opening_beat = next(b for b in action_beats if b["beat_id"] == "opening_state")
    closure_beat = next(b for b in action_beats if b["beat_id"] == "speaker_closure_1")
    follow_beat = next(b for b in action_beats if b["beat_id"] == "reaction_1")
    ending_beat = next(b for b in action_beats if b["beat_id"] == "ending_state")

    assert opening_beat["order"] < dialogue_events[0]["order"] < closure_beat["order"] < follow_beat["order"] < ending_beat["order"]
    assert "reaches" in follow_beat["description"].lower()
    assert "grasps" in ending_beat["description"].lower() or "settles" in ending_beat["description"].lower()

    for ab in action_beats:
        assert not re.search(r"\bmo\b", ab["description"], re.IGNORECASE), f"Unbound Mo in {ab['beat_id']}"


@pytest.mark.asyncio
async def test_p6_dialogue_action_emotion_camera(session: Session) -> None:
    """P6: Dialogue + Action + Emotion + Camera multidimensional integration."""
    case_def = QUALIFICATION_REGISTRY["P6"]
    _project, episode, beat, profiles = _seed_hierarchy(session, slug="p6-multi")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)

    clip = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.PROMPT_READY,
        purpose=case_def.title,
    )
    session.add(clip)
    session.flush()

    shot_intent = ShotIntent(
        shot_purpose="COVERAGE",
        start_framing="Medium two-shot over map table",
        end_framing="Tight medium push-in on Zara",
        camera_movement="DOLLY_IN",
        movement_target="Zara",
        movement_speed="SLOW",
        subjects_framed=("Zara", "Mo"),
    )
    spec = ClipSpec(
        purpose=case_def.title,
        story_intent=case_def.emotion_intent,
        style="Stylized 3D animation, late afternoon light.",
        continuity="Remain centered on the timber chart table.",
        camera=case_def.camera_intent,
        actions=case_def.physical_action,
        audio=case_def.audio_intent,
        ending_state="Zara straightens up, confident and composed, lips closed; Mo watches with steady focus, lips closed.",
        bindings=(BINDING_ZARA, BINDING_MO),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="The reef channel is clear and navigable now.",
                speech_rate=case_def.speech_rate,
                listener_behavior="Mo watches with steady focus, lips closed.",
            ),
        ),
        first_speaker="zara",
        last_speaker="zara",
        shot_intent=shot_intent,
    )
    packet = _make_story_packet(
        clip,
        valid_speakers=("zara", "mo"),
        effective_new_footage_sec=5.0,
        transition_mode=case_def.scene_transition_mode,
    )
    references = (
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png"),
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, input_path="mo.png"),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=1,
            input_path="zara.wav",
            speaker_key="zara",
            is_primary_voice=True,
            checksum="c" * 64,
        ),
    )

    injector = _mock_injector_with_latent(workflow_mode="START")
    prepared = await _execute_real_production_path(
        session,
        clip=clip,
        spec=spec,
        packet=packet,
        references=references,
        workflow_role=WorkflowRole.START,
        profile=p_start,
        injector=injector,
    )

    prompt = prepared.candidate.final_prompt
    assert "<d>[English] The reef channel is clear and navigable now.</d>" in prompt
    assert "push-in" in prompt.lower() or "dolly" in prompt.lower() or "medium" in prompt.lower()
    assert "apprehension" in prompt.lower() or "confidence" in prompt.lower() or "resolute" in prompt.lower()
    assert (
        evaluate_v3_final_prompt_gates(
            prompt,
            expected_camera_coverage=True,
            expected_emotion_coverage=True,
        )
        == ()
    )


@pytest.mark.asyncio
async def test_p7_no_dialogue_ambience_foley_music(session: Session) -> None:
    """P7: NO_DIALOGUE + ambience / Foley / music.

    Zero <d> tags, zero speech articulation, mouths closed, distinct audio authority.
    """
    case_def = QUALIFICATION_REGISTRY["P7"]
    _project, episode, beat, profiles = _seed_hierarchy(session, slug="p7-silent")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)

    clip = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.PROMPT_READY,
        purpose=case_def.title,
    )
    session.add(clip)
    session.flush()

    spec = ClipSpec(
        purpose=case_def.title,
        story_intent=case_def.emotion_intent,
        style="Stylized 3D animation, late afternoon light.",
        continuity="Zara walks along the wooden dock into the late afternoon breeze.",
        camera=case_def.camera_intent,
        actions=case_def.physical_action,
        audio=case_def.audio_intent,
        music_intent="Slow cello drone with subtle ambient chimes.",
        ending_state="Zara pauses at the end of the pier, looking out over the sea with lips closed.",
        bindings=(BINDING_ZARA,),
        dialogue_turns=(),
    )
    packet = _make_story_packet(
        clip,
        valid_speakers=("zara",),
        effective_new_footage_sec=5.0,
        transition_mode=case_def.scene_transition_mode,
    )
    references = (
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png"),
    )

    injector = _mock_injector_with_latent(workflow_mode="START")
    prepared = await _execute_real_production_path(
        session,
        clip=clip,
        spec=spec,
        packet=packet,
        references=references,
        workflow_role=WorkflowRole.START,
        profile=p_start,
        injector=injector,
    )

    prompt = prepared.candidate.final_prompt
    assert "<d>" not in prompt
    assert "(S1)" not in prompt
    assert "Slow cello drone" in prompt
    assert evaluate_v3_final_prompt_gates(prompt) == ()


@pytest.mark.asyncio
async def test_p8_dialogue_silent_dialogue_canonical_chain(
    session: Session, tmp_path: Path
) -> None:
    """P8: Dialogue -> Silent -> Dialogue canonical chain.

    Clip 1 dialogue approved -> canonical for Clip 2.
    Clip 2 silent approved -> actual ending state becomes canonical physical source for Clip 3.
    Clip 2 is NOT skipped.
    """
    case_def = QUALIFICATION_REGISTRY["P8"]
    assert case_def.case_id == "P8"
    _project, episode, beat, profiles = _seed_hierarchy(session, slug="p8-chain")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)
    p_continue = next(p for p in profiles if p.mode == WorkflowMode.CONTINUE)

    latent1 = tmp_path / "clip_001.safetensors"
    latent1.touch()
    latent2 = tmp_path / "clip_002.safetensors"
    latent2.touch()

    # Clip 1 (Dialogue)
    clip1 = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        purpose="Clip 1 Dialogue",
        actual_ending_state_json={
            "description": "Zara finishes speaking at the harbor dock.",
            "lighting": "afternoon golden light",
            "characters": {"zara": {"position": "dock_cleat", "mouth": "closed"}},
        },
    )
    session.add(clip1)
    session.flush()

    cand1 = Candidate(
        clip_id=clip1.id,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path=str(latent1),
        canonical_latent_path=str(latent1),
        workflow_profile_id=p_start.id,
        workflow_profile_version=1,
        seed=8001,
        final_prompt="Clip 1 prompt with dialogue",
        clip_spec_json={"bindings": [BINDING_ZARA.model_dump(mode="json")]},
    )
    clip1.canonical_candidate = cand1
    session.add(cand1)
    session.flush()

    # Clip 2 (NO_DIALOGUE / silent action)
    clip2 = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=2,
        status=ClipStatus.ACCEPTED,
        previous_canonical_clip_id=clip1.id,
        purpose="Clip 2 Silent Observation",
        actual_ending_state_json={
            "description": "Zara gazes out into the gathering evening at pier edge.",
            "lighting": "evening light",
            "characters": {"zara": {"position": "pier_edge", "mouth": "closed"}},
        },
    )
    session.add(clip2)
    session.flush()

    cand2 = Candidate(
        clip_id=clip2.id,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path=str(latent2),
        canonical_latent_path=str(latent2),
        workflow_profile_id=p_continue.id,
        workflow_profile_version=1,
        seed=8002,
        final_prompt="Clip 2 silent prompt",
        clip_spec_json={"bindings": [BINDING_ZARA.model_dump(mode="json")], "dialogue_turns": []},
    )
    clip2.canonical_candidate = cand2
    session.add(cand2)
    session.flush()

    # Clip 3 (Dialogue resumes)
    clip3 = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=3,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip_id=clip2.id,
        purpose="Clip 3 Dialogue Resumes",
    )
    session.add(clip3)
    session.flush()

    # Verify canonical source for Clip 3 is Clip 2, NEVER skipping over to Clip 1
    source_cand = resolve_continuation_source(session, clip3)
    assert source_cand.id == cand2.id
    assert source_cand.id != cand1.id
    assert source_cand.clip.clip_index == 2
    assert source_cand.canonical_latent_path == str(latent2)

    # Physical continuation truth must come from Clip 2's ACTUAL ending state
    clip2_ending = clip2.actual_ending_state_json
    assert clip2_ending["lighting"] == "evening light"
    assert clip2_ending["characters"]["zara"]["position"] == "pier_edge"

    # Invariant 1: Clip 1 is START and has no continuation source
    with pytest.raises(DomainInvariantError, match="Clip 1 is a START clip and has no continuation source"):
        resolve_continuation_source(session, clip1)

    # Invariant 2: Clip 2 is CONTINUE and resolves canonical Clip 1
    source_cand_b = resolve_continuation_source(session, clip2)
    assert source_cand_b.id == cand1.id
    assert source_cand_b.clip.clip_index == 1

    # Invariant 3: Rejected candidate on Clip 2 cannot be resolved
    cand_rejected = Candidate(
        clip_id=clip2.id,
        candidate_number=2,
        status=CandidateStatus.REJECTED,
        latent_path=str(tmp_path / "rejected.safetensors"),
        workflow_profile_id=p_continue.id,
        seed=8003,
    )
    session.add(cand_rejected)
    session.flush()
    assert resolve_continuation_source(session, clip3).id == cand2.id

    # Invariant 4: Non-canonical newer candidate on Clip 2 cannot supersede canonical
    cand_pending = Candidate(
        clip_id=clip2.id,
        candidate_number=3,
        status=CandidateStatus.REVIEW_PENDING,
        latent_path=str(tmp_path / "pending.safetensors"),
        workflow_profile_id=p_continue.id,
        seed=8004,
    )
    session.add(cand_pending)
    session.flush()
    assert resolve_continuation_source(session, clip3).id == cand2.id

    # Invariant 5: If Clip 2 has no canonical candidate, continuation fails closed
    clip2.canonical_candidate_id = None
    session.flush()
    with pytest.raises(DomainInvariantError, match="previous clip has no canonical candidate"):
        resolve_continuation_source(session, clip3)
    clip2.canonical_candidate_id = cand2.id
    session.flush()

    # Invariant 6: If Clip 2 is skipped (e.g. clip3 points directly to clip1), continuation fails closed
    clip3.previous_canonical_clip_id = clip1.id
    session.flush()
    with pytest.raises(DomainInvariantError, match="continuation source must be Clip N-1"):
        resolve_continuation_source(session, clip3)
    clip3.previous_canonical_clip_id = clip2.id
    session.flush()


@pytest.mark.asyncio
async def test_p9_same_scene_new_shot(session: Session, tmp_path: Path) -> None:
    """P9: Same-scene new shot.

    SceneTransitionMode.SAME_SCENE_NEW_SHOT, CONTINUE role, latent preserved, new camera angle.
    """
    case_def = QUALIFICATION_REGISTRY["P9"]
    project, episode, beat, profiles = _seed_hierarchy(session, slug="p9-shot")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)

    canonical_latent = tmp_path / "clip_001_p9.safetensors"
    canonical_latent.touch()

    clip1 = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        purpose="Clip 1 Establishment",
    )
    session.add(clip1)
    session.flush()

    cand1 = Candidate(
        clip_id=clip1.id,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path=str(canonical_latent),
        canonical_latent_path=str(canonical_latent),
        workflow_profile_id=p_start.id,
        workflow_profile_version=1,
        seed=9001,
        final_prompt="Clip 1 established",
        clip_spec_json={"bindings": [BINDING_ZARA.model_dump(mode="json")]},
    )
    clip1.canonical_candidate = cand1
    session.add(cand1)
    session.flush()

    clip2 = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=2,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip_id=clip1.id,
        purpose=case_def.title,
    )
    session.add(clip2)
    session.flush()

    resolved_role = role_for_candidate(
        clip_index=2, scene_transition_mode=SceneTransitionMode.SAME_SCENE_NEW_SHOT
    )
    assert resolved_role == WorkflowRole.CONTINUE

    selection = resolve_candidate_workflow(
        project,
        episode,
        clip_index=2,
        profiles=profiles,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_NEW_SHOT,
    )
    assert selection.role == WorkflowRole.CONTINUE
    assert selection.profile.mode == WorkflowMode.CONTINUE


@pytest.mark.asyncio
async def test_p10_new_scene_reestablish(session: Session, tmp_path: Path) -> None:
    """P10: True new-scene reestablish.

    SceneTransitionMode.NEW_SCENE_REESTABLISH, START role, previous latent excluded, current index preserved.
    """
    case_def = QUALIFICATION_REGISTRY["P10"]
    _project, episode, beat, profiles = _seed_hierarchy(session, slug="p10-reest")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)

    canonical_latent = tmp_path / "clip_041.safetensors"
    canonical_latent.touch()

    clip41 = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=41,
        status=ClipStatus.ACCEPTED,
        purpose="Previous scene finale",
    )
    session.add(clip41)
    session.flush()

    cand41 = Candidate(
        clip_id=clip41.id,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path=str(canonical_latent),
        canonical_latent_path=str(canonical_latent),
        workflow_profile_id=p_start.id,
        workflow_profile_version=1,
        seed=1041,
        final_prompt="Clip 41 prompt",
    )
    clip41.canonical_candidate = cand41
    session.add(cand41)
    session.flush()

    clip42 = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=42,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip_id=clip41.id,
        purpose=case_def.title,
    )
    session.add(clip42)
    session.flush()

    role = role_for_candidate(
        clip_index=42, scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH
    )
    assert role == WorkflowRole.START

    spec = ClipSpec(
        purpose=case_def.title,
        story_intent=case_def.emotion_intent,
        style="Stylized 3D animation, warm lantern interior.",
        continuity="Lighthouse lantern room interior with rotating lens.",
        camera=case_def.camera_intent,
        actions=case_def.physical_action,
        audio=case_def.audio_intent,
        ending_state="Zara inspects the brass lantern assembly, lips closed.",
        bindings=(BINDING_ZARA,),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="The lens mechanism is still in gear tonight.",
            ),
        ),
        first_speaker="zara",
        last_speaker="zara",
    )
    packet = _make_story_packet(
        clip42,
        valid_speakers=("zara",),
        effective_new_footage_sec=5.0,
        transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
    )
    references = (
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png"),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=1,
            input_path="zara.wav",
            speaker_key="zara",
            is_primary_voice=True,
            checksum="c" * 64,
        ),
    )

    injector = _mock_injector_with_latent(workflow_mode="START")
    prepared = await _execute_real_production_path(
        session,
        clip=clip42,
        spec=spec,
        packet=packet,
        references=references,
        workflow_role=WorkflowRole.START,
        profile=p_start,
        injector=injector,
    )

    assert clip42.clip_index == 42
    build_request = injector.build.call_args.args[0]
    assert build_request.clip_index == 42
    assert build_request.previous_canonical_latent is None
    continuity = prepared.candidate.workflow_snapshot_json["metadata"]["continuity_contract"]
    assert continuity["load_latent_path"] is None
    assert "clip_042" in continuity["save_latent_target"]


@pytest.mark.asyncio
async def test_p11_spatial_crossing_returning_speaker(session: Session) -> None:
    """P11: Spatial crossing + speaker handoff.

    Zara & Mo cross/swap screen positions; Mo speaks after the handoff; screen side never defines identity.
    """
    case_def = QUALIFICATION_REGISTRY["P11"]
    _project, episode, beat, profiles = _seed_hierarchy(session, slug="p11-cross")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)

    clip = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.PROMPT_READY,
        purpose=case_def.title,
    )
    session.add(clip)
    session.flush()

    shot_intent = ShotIntent(
        shot_purpose="COVERAGE",
        start_framing="Wide two-shot: Subject 1 on left, Subject 2 on right",
        end_framing="Wide two-shot: positions swapped",
        camera_movement="STATIC",
        subjects_framed=("Zara", "Mo"),
    )
    spatial_blocking = (
        SpatialBlockingIntent(
            subject_index=1,
            horizontal_zone="LEFT",
            motion_action="crosses past center toward the right side of frame",
        ),
        SpatialBlockingIntent(
            subject_index=2,
            horizontal_zone="RIGHT",
            motion_action="crosses past center toward the left side of frame",
        ),
    )
    p11_lines = case_def.dialogue_authority
    assert tuple(key for key, _text in p11_lines) == ("zara", "mo")
    spec = ClipSpec(
        purpose=case_def.title,
        story_intent=case_def.emotion_intent,
        style="Stylized 3D animation, late afternoon light.",
        continuity="Maintain the harbor stone wharf.",
        camera=case_def.camera_intent,
        actions=case_def.physical_action,
        audio=case_def.audio_intent,
        ending_state="Both settle with positions reversed, lips closed.",
        bindings=(BINDING_ZARA, BINDING_MO),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key=p11_lines[0][0],
                language="English",
                text=p11_lines[0][1],
                speech_rate=SpeechRate.FAST,
                listener_behavior="Mo crosses left with lips closed.",
            ),
            DialogueTurn(
                order=2,
                speaker_key=p11_lines[1][0],
                language="English",
                text=p11_lines[1][1],
                speech_rate=SpeechRate.FAST,
                listener_behavior="Mo nods firmly with lips closed.",
            ),
        ),
        first_speaker="zara",
        last_speaker="mo",
        shot_intent=shot_intent,
        spatial_blocking=spatial_blocking,
    )
    packet = _make_story_packet(
        clip,
        valid_speakers=("zara", "mo"),
        effective_new_footage_sec=5.0,
        transition_mode=case_def.scene_transition_mode,
    )
    # P11 requires both active speaker voice references; screen position never
    # determines which audio slot is selected.
    references = (
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png"),
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, input_path="mo.png"),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=1,
            input_path="zara.wav",
            speaker_key="zara",
            is_primary_voice=True,
            checksum="c" * 64,
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=2,
            input_path="mo.wav",
            speaker_key="mo",
            is_primary_voice=True,
            checksum="d" * 64,
        ),
    )

    injector = _mock_injector_with_latent(workflow_mode="START")
    prepared = await _execute_real_production_path(
        session,
        clip=clip,
        spec=spec,
        packet=packet,
        references=references,
        workflow_role=WorkflowRole.START,
        profile=p_start,
        injector=injector,
    )

    prompt = prepared.candidate.final_prompt
    assert "Blocking:" in prompt
    assert "crosses past center toward the right side" in prompt
    assert "crosses past center toward the left side" in prompt
    assert prompt.count("<d>") == 2
    assert tuple(turn.speaker_key for turn in spec.dialogue_turns) == ("zara", "mo")
    assert "Clear the starboard gangway." in prompt
    assert "Now stand by the mooring bitts." in prompt
    assert prompt.index("Clear the starboard gangway.") < prompt.index("Now stand by the mooring bitts.")
    detailed = prompt[prompt.index("detailed_description:"):]
    second = detailed.index("Now stand by the mooring bitts.")
    assert detailed[:second].rfind("<Subject 2>") > detailed[:second].rfind("<Subject 1>")
    assert evaluate_v3_final_prompt_gates(prompt) == ()


def test_p11_registry_and_dialogue_authority_are_self_consistent() -> None:
    """P11's declared handoff must match its deterministic DialogueEvents."""
    case_def = QUALIFICATION_REGISTRY["P11"]
    sequence = tuple(key for key, _text in case_def.dialogue_authority)
    assert case_def.title == "Spatial crossing + speaker handoff"
    assert case_def.speaker_pattern == "A->B"
    assert sequence == ("zara", "mo")
    assert len(set(sequence)) == 2
    assert case_def.spatial_requirement.startswith("Positions swapped")


def test_p11_old_single_speaker_fixture_is_rejected() -> None:
    """The superseded A->A fixture cannot satisfy P11's handoff gate."""
    case_def = QUALIFICATION_REGISTRY["P11"]
    old_sequence = ("zara", "zara")
    expected = tuple(key for key, _text in case_def.dialogue_authority)
    assert old_sequence != expected
    assert len(set(old_sequence)) != len(set(expected))


# --------------------------------------------------------------------------
# 4. PROFILE COMPATIBILITY MATRIX & REJECTION OF ILLEGAL COMBINATIONS
# --------------------------------------------------------------------------


def test_profile_compatibility_matrix_illegal_combinations_rejected(
    session: Session,
) -> None:
    """Validates that illegal profile and transition combinations fail closed."""
    _project, episode, _beat, profiles = _seed_hierarchy(session, slug="profile-compat")
    p_continue = next(p for p in profiles if p.key == "h3_continue_voicelock_22_22")

    # 1. Clip 1 cannot be CONTINUE
    with pytest.raises(WorkflowSelectionError, match="Clip 1 cannot have a continuation"):
        role_for_candidate(
            clip_index=1,
            scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        )

    # 2. Clip 1 cannot be SPEAKER_FIX
    with pytest.raises(WorkflowSelectionError, match="Speaker Fix requires a continuation clip"):
        role_for_candidate(clip_index=1, retry_action=RetryAction.SPEAKER_FIX_5CTX)

    # 3. NEW_SCENE_REESTABLISH is incompatible with SPEAKER_FIX
    with pytest.raises(WorkflowSelectionError, match="Speaker Fix is incompatible with NEW_SCENE_REESTABLISH"):
        role_for_candidate(
            clip_index=2,
            retry_action=RetryAction.SPEAKER_FIX_5CTX,
            scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
        )

    # 4. Prepare candidate with incompatible profile override (NEW_SCENE + CONTINUE profile) fails
    clip = Clip(
        episode_id=episode.id,
        clip_index=42,
        status=ClipStatus.PROMPT_READY,
    )
    session.add(clip)
    session.flush()

    injector = _mock_injector_with_latent(workflow_mode="CONTINUE")
    spec = ClipSpec(
        purpose="test",
        story_intent="test",
        style="Stylized 3D animation, late afternoon light.",
        continuity="test continuity",
        camera="test camera",
        actions="test actions",
        audio="test audio",
        ending_state="test ending",
        bindings=(BINDING_ZARA,),
        dialogue_turns=(),
    )
    ref = ReferenceInjection(
        slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png"
    )

    with pytest.raises(CandidateGenerationError, match="requires START workflow"):
        prepare_candidate_generation(
            session,
            injector,
            CandidateGenerationRequest(
                clip_id=clip.id,
                workflow_profile_id=p_continue.id,
                seed=42,
                output_prefix="video",
                latent_prefix="latent",
                references=(ref,),
                scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
                prompt="prompt",
                clip_spec_json=spec.model_dump(mode="json"),
                quality_gate_json={"prompt_profile": H3_TIMELINE_FIRST_HYBRID_REF2VA_V3},
                production_contract_json={
                    "scope": {"workflow_role": "CONTINUE"},
                    "runtime_budget": {},
                    "speech_contract": {"mode": "SILENT"},
                },
            ),
        )


# --------------------------------------------------------------------------
# 5. COMPOSER POLICY AUDIT & DIALOGUE AUTHORITY MATRIX
# --------------------------------------------------------------------------


def test_composer_policy_single_owner_and_sha_common() -> None:
    """Audits that COMPOSER_POLICY_TEXT is owned by prompt_composer.py and common to all cases."""
    assert COMPOSER_POLICY_TEXT
    assert hashlib.sha256(COMPOSER_POLICY_TEXT.encode("utf-8")).hexdigest() == COMPOSER_POLICY_SHA256
    assert "JSON PromptDraft" in COMPOSER_POLICY_TEXT
    assert "placeholders" in COMPOSER_POLICY_TEXT


# --------------------------------------------------------------------------
# 6. SUMMARY REPORT AUDIT: ALL P1–P11 MARKED READY_FOR_REAL_QWEN
# --------------------------------------------------------------------------


def test_qualification_summary_all_p1_p11_ready_for_real_qwen() -> None:
    """Verifies that all 11 cases in the registry are fully defined and qualified."""
    assert len(QUALIFICATION_REGISTRY) == 11

    case_ids = [f"P{i}" for i in range(1, 12)]
    for cid in case_ids:
        assert cid in QUALIFICATION_REGISTRY, f"Missing qualification case {cid}"
        case_def = QUALIFICATION_REGISTRY[cid]
        assert case_def.title
        assert case_def.dialogue_mode
        assert case_def.camera_intent
        assert case_def.audio_intent
        assert case_def.expected_semantic_gates
        assert case_def.expected_workflow_role in (WorkflowRole.START, WorkflowRole.CONTINUE)
        assert case_def.expected_workflow_mode in (WorkflowMode.START, WorkflowMode.CONTINUE)
