"""R5 - P1-P11 Real-Qwen Zero-H3 Qualification Test Suite.

Validates the stochastic PromptComposer/model boundary across all 11 V3
production paths using the live local Qwen model served by llama.cpp.

Zero ComfyUI, zero GPU video rendering. Opt-in via H3_REAL_QWEN_QUALIFICATION=1.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from test_p1_p11_v3_readiness_matrix import (
    BINDING_MO,
    BINDING_ZARA,
    QUALIFICATION_REGISTRY,
    _make_story_packet,
    _seed_hierarchy,
)

from h3_studio.db.models import Base, Candidate, Clip
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceSlotKind,
    SceneTransitionMode,
    SpeechRate,
    WorkflowMode,
    WorkflowRole,
)
from h3_studio.domain.invariants import resolve_continuation_source
from h3_studio.integrations.llm.llama_cpp import LlamaCppProvider
from h3_studio.integrations.llm.protocol import (
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMHealth,
    LLMProvider,
)
from h3_studio.planning.candidate_adapter import build_candidate_generation_request
from h3_studio.planning.prompt_composition_v3 import (
    H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
    evaluate_v3_final_prompt_gates,
)
from h3_studio.planning.schemas import ClipSpec, ExecutableClipSpec
from h3_studio.production.dialogue_arc import (
    DialogueArcTurn,
    build_dialogue_arc_plan,
)
from h3_studio.production.dialogue_continuation import (
    advance_continuation_after_approval,
    continuation_dialogue_turns,
    current_continuation_segment,
    materialize_dialogue_arc,
    materialize_next_continuation_clip,
)
from h3_studio.production.director import ShotIntent, SpatialBlockingIntent
from h3_studio.production.prompt_composer import (
    COMPOSER_POLICY_TEXT,
    LLMProviderPromptComposer,
)
from h3_studio.production.speaker_binding import DialogueTurn
from h3_studio.workflows.injector import ReferenceInjection

pytestmark = pytest.mark.skipif(
    os.getenv("H3_REAL_QWEN_QUALIFICATION") != "1",
    reason="Opt-in real Qwen qualification suite (requires live llama-server)",
)


@dataclass
class CallMetric:
    duration_sec: float
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    success: bool
    error: str | None = None


class TelemetryRecordingProvider(LLMProvider):
    """Wraps an LLMProvider to record exact token metrics, timing, and errors."""

    def __init__(self, inner: LLMProvider) -> None:
        self.inner = inner
        self.calls: list[CallMetric] = []

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        t0 = time.perf_counter()
        try:
            resp = await self.inner.generate(request)
            dt = time.perf_counter() - t0
            usage = resp.usage or {}
            self.calls.append(
                CallMetric(
                    duration_sec=dt,
                    prompt_tokens=int(usage.get("prompt_tokens", 0)),
                    completion_tokens=int(usage.get("completion_tokens", 0)),
                    total_tokens=int(usage.get("total_tokens", 0)),
                    success=True,
                )
            )
            return resp
        except Exception as exc:
            dt = time.perf_counter() - t0
            self.calls.append(
                CallMetric(
                    duration_sec=dt,
                    prompt_tokens=0,
                    completion_tokens=0,
                    total_tokens=0,
                    success=False,
                    error=str(exc),
                )
            )
            raise

    async def health(self) -> LLMHealth:
        return await self.inner.health()


# Shared test engine
_engine = create_engine("sqlite:///:memory:")
Base.metadata.create_all(_engine)

# Shared metrics collector across the test run
GLOBAL_CALL_METRICS: list[CallMetric] = []
TRIAL_RESULTS: list[dict[str, Any]] = []


def _build_case_inputs(
    case_id: str, session: Session
) -> tuple[Clip, ExecutableClipSpec, Any, tuple[ReferenceInjection, ...], Any]:
    if case_id == "P8":
        return _build_p8_chain_inputs(session, stage="A")
    cdef = QUALIFICATION_REGISTRY[case_id]
    _project, episode, beat, profiles = _seed_hierarchy(session, slug=f"{case_id.lower()}-real")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)

    # Derive the required workflow mode from the typed case definition.
    # Cases that need CONTINUE authority must receive the continuation profile and
    # a properly-linked predecessor clip; cases that need START receive the start
    # profile with clip_index=1 and no predecessor.
    is_continue_case = cdef.expected_workflow_role == WorkflowRole.CONTINUE
    p_continue = next(p for p in profiles if p.mode == WorkflowMode.CONTINUE)

    clip = None
    if case_id != "P4":
        if is_continue_case:
            # Build a minimal synthetic predecessor clip (ACCEPTED, canonical candidate)
            # so that the CONTINUE target clip has a legal previous_canonical_clip_id.
            # The synthetic predecessor is NOT a real H3 artifact and must never be
            # treated as campaign canonical state.
            pred_index = 1 if case_id != "P10" else 41
            pred_clip = Clip(
                episode_id=episode.id,
                act_id=beat.scene.act_id,
                scene_id=beat.scene_id,
                beat_id=beat.id,
                clip_index=pred_index,
                status=ClipStatus.ACCEPTED,
                purpose=f"{cdef.title} - synthetic predecessor (qualification fixture only)",
            )
            session.add(pred_clip)
            session.flush()

            pred_cand = Candidate(
                clip_id=pred_clip.id,
                candidate_number=1,
                status=CandidateStatus.APPROVED,
                latent_path=f"/dev/null/synthetic_zero_h3_{case_id.lower()}_pred.safetensors",
                canonical_latent_path=f"/dev/null/synthetic_zero_h3_{case_id.lower()}_pred.safetensors",
                workflow_profile_id=p_start.id,
                workflow_profile_version=1,
                seed=9000 + int(case_id[1:]),
                final_prompt=f"{case_id} synthetic predecessor prompt",
                clip_spec_json={
                    "synthetic_zero_h3": True,
                    "real_h3_rendered": False,
                    "real_h3_canonical": False,
                    "not_eligible_for_real_h3_continuation": True,
                    "bindings": [BINDING_ZARA.model_dump(mode="json")],
                },
            )
            pred_clip.canonical_candidate = pred_cand
            session.add(pred_cand)
            session.flush()

            clip = Clip(
                episode_id=episode.id,
                act_id=beat.scene.act_id,
                scene_id=beat.scene_id,
                beat_id=beat.id,
                clip_index=pred_index + 1,
                status=ClipStatus.PROMPT_READY,
                previous_canonical_clip_id=pred_clip.id,
                purpose=cdef.title,
            )
        else:
            clip = Clip(
                episode_id=episode.id,
                act_id=beat.scene.act_id,
                scene_id=beat.scene_id,
                beat_id=beat.id,
                clip_index=1 if case_id != "P10" else 42,
                status=ClipStatus.PROMPT_READY,
                purpose=cdef.title,
            )
        session.add(clip)
        session.flush()

    turns: tuple[DialogueTurn, ...] = ()
    if case_id == "P1":
        turns = (
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="The tide has turned, clearing the deep harbor channel.",
                speech_rate=cdef.speech_rate,
                listener_behavior="Mo listens with lips closed.",
            ),
        )
    elif case_id == "P2":
        turns = (
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="First part of Zara's long navigation log.",
                speech_rate=cdef.speech_rate,
            ),
        )
    elif case_id == "P3":
        turns = (
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="Pins secure?",
                listener_behavior="Mo listens with closed lips.",
            ),
            DialogueTurn(
                order=2,
                speaker_key="mo",
                language="English",
                text="All secure.",
                listener_behavior="Zara listens with closed lips.",
            ),
            DialogueTurn(
                order=3,
                speaker_key="zara",
                language="English",
                text="Cast off.",
                listener_behavior="Mo turns to lines.",
            ),
        )
    elif case_id == "P4":
        turns_p4 = (
            DialogueArcTurn(order=1, speaker_key="zara", text="The channel marker is gone."),
            DialogueArcTurn(order=2, speaker_key="mo", text="I noticed that at dawn."),
            DialogueArcTurn(order=3, speaker_key="zara", text="Did anyone report it to the harbor master?"),
            DialogueArcTurn(order=4, speaker_key="mo", text="The office was locked tight."),
            DialogueArcTurn(order=5, speaker_key="zara", text="Then we navigate by depth soundings alone."),
        )
        arc_plan = build_dialogue_arc_plan(
            continuation_id="p4-multi-arc",
            participants=("zara", "mo"),
            turns=turns_p4,
            relationship_progression="Cautious mutual reliance",
            effective_new_footage_sec=5.0,
        )

        clip1 = Clip(
            episode_id=episode.id,
            act_id=beat.scene.act_id,
            scene_id=beat.scene_id,
            beat_id=beat.id,
            clip_index=1,
            status=ClipStatus.ACCEPTED,
            purpose="P4 Arc Predecessor (Segment 1)",
            actual_ending_state_json={
                "synthetic_zero_h3": True,
                "real_h3_rendered": False,
                "real_h3_canonical": False,
                "not_eligible_for_real_h3_continuation": True,
                "environment_state": {"location": "Wheelhouse helm station"},
                "speaker_boundary": {"last_speaker": "mo"},
            },
        )
        session.add(clip1)
        session.flush()

        cand1 = Candidate(
            clip_id=clip1.id,
            candidate_number=1,
            status=CandidateStatus.APPROVED,
            latent_path="/dev/null/synthetic_zero_h3_p4_clip1.safetensors",
            canonical_latent_path="/dev/null/synthetic_zero_h3_p4_clip1.safetensors",
            workflow_profile_id=p_start.id,
            workflow_profile_version=1,
            seed=4001,
            final_prompt="P4 Segment 1 approved predecessor prompt",
            clip_spec_json={
                "synthetic_zero_h3": True,
                "real_h3_rendered": False,
                "real_h3_canonical": False,
                "not_eligible_for_real_h3_continuation": True,
                "bindings": [BINDING_ZARA.model_dump(mode="json"), BINDING_MO.model_dump(mode="json")],
            },
        )
        clip1.canonical_candidate = cand1
        session.add(cand1)
        session.flush()

        plan_rec = materialize_dialogue_arc(
            session,
            project_id=_project.id,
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
        assert clip2.previous_canonical_clip_id == clip1.id

        seg2_turns = continuation_dialogue_turns(seg2, plan=plan_rec)
        turns = tuple(
            DialogueTurn(
                order=i,
                speaker_key=t["speaker_key"],
                language="English",
                text=t["text"],
                speech_rate=cdef.speech_rate,
                listener_behavior="Mo listens with closed lips.",
            )
            for i, t in enumerate(seg2_turns, 1)
        )
        clip = clip2
    elif case_id == "P5":
        turns = (
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="Heading west toward the open reef passage immediately.",
                speech_rate=SpeechRate.FAST,
            ),
        )
    elif case_id == "P6":
        turns = (
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="The reef channel is clear and navigable now.",
                speech_rate=cdef.speech_rate,
                listener_behavior="Mo watches with steady focus, lips closed.",
            ),
        )
    elif case_id == "P7":
        turns = ()
    elif case_id == "P8":
        turns = (
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="The tide has completely cleared the passage.",
                speech_rate=cdef.speech_rate,
                listener_behavior="Mo watches with closed lips.",
            ),
        )
    elif case_id == "P9":
        turns = (
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="The outer beacons are visible from this angle.",
                speech_rate=cdef.speech_rate,
                listener_behavior="Mo watches with closed lips.",
            ),
        )
    elif case_id == "P10":
        turns = (
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="The lens mechanism is still in gear tonight.",
                speech_rate=cdef.speech_rate,
                listener_behavior="Mo watches with closed lips.",
            ),
        )
    elif case_id == "P11":
        p11_lines = QUALIFICATION_REGISTRY["P11"].dialogue_authority
        turns = (
            DialogueTurn(
                order=1,
                speaker_key=p11_lines[0][0],
                language="English",
                text=p11_lines[0][1],
                listener_behavior="Mo crosses left with lips closed.",
            ),
            DialogueTurn(
                order=2,
                speaker_key=p11_lines[1][0],
                language="English",
                text=p11_lines[1][1],
                listener_behavior="Mo nods with lips closed.",
            ),
        )

    shot_intent = None
    if case_id == "P6":
        shot_intent = ShotIntent(
            shot_purpose="COVERAGE",
            start_framing="Medium two-shot over map table",
            end_framing="Tight medium push-in on Zara",
            camera_movement="DOLLY_IN",
            movement_target="Zara",
            movement_speed="SLOW",
            subjects_framed=("Zara", "Mo"),
        )
    elif case_id == "P11":
        shot_intent = ShotIntent(
            shot_purpose="COVERAGE",
            start_framing="Wide two-shot: S1 left, S2 right",
            end_framing="Wide two-shot: positions swapped",
            camera_movement="STATIC",
            subjects_framed=("Zara", "Mo"),
        )

    spatial_blocking: tuple[SpatialBlockingIntent, ...] = ()
    if case_id == "P11":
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

    two_character_cases = ("P1", "P3", "P4", "P6", "P11")
    bindings = (BINDING_ZARA, BINDING_MO) if case_id in two_character_cases else (BINDING_ZARA,)
    valid_speakers = ("zara", "mo") if case_id in two_character_cases else ("zara",)

    spec = ClipSpec(
        purpose=cdef.title,
        story_intent=cdef.emotion_intent,
        style="Stylized 3D animation, late afternoon light.",
        continuity=(
            "Zara reaches firmly for the helm."
            if case_id == "P5"
            else "Maintain scene continuity."
        ),
        camera=cdef.camera_intent,
        actions=cdef.physical_action,
        audio=cdef.audio_intent,
        music_intent="Slow cello drone with subtle ambient chimes." if case_id == "P7" else "N/A",
        ending_state=(
            "Zara straightens up, confident and composed, lips closed; Mo watches with steady focus, lips closed."
            if case_id == "P6"
            else (
                "Both settle with closed lips."
                if case_id in two_character_cases
                else (
                    "Zara grasps the wheel firmly with lips closed."
                    if case_id == "P5"
                    else "Zara settles with closed lips."
                )
            )
        ),
        bindings=bindings,
        dialogue_turns=turns,
        first_speaker=turns[0].speaker_key if turns else None,
        last_speaker=turns[-1].speaker_key if turns else None,
        shot_intent=shot_intent,
        spatial_blocking=spatial_blocking,
    )
    spec_to_use = ExecutableClipSpec.model_validate(
        spec.model_dump() | {"proposal_sha256": "p" * 64, "compiled_authority_hash": "c" * 64}
    )
    transition_mode = cdef.scene_transition_mode if case_id in ("P4", "P9", "P10") else None
    synthetic_ending = (
        {
            "synthetic_zero_h3": True,
            "real_h3_rendered": False,
            "real_h3_canonical": False,
            "not_eligible_for_real_h3_continuation": True,
            "environment_state": {"location": "Wheelhouse helm station"},
            "speaker_boundary": {"last_speaker": "mo"},
        }
        if case_id == "P4"
        else None
    )
    packet = _make_story_packet(
        clip,
        valid_speakers=valid_speakers,
        effective_new_footage_sec=5.0,
        transition_mode=transition_mode,
        previous_ending=synthetic_ending,
    )
    refs = [
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png")
    ]
    if case_id in two_character_cases:
        refs.append(
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, input_path="mo.png"
            )
        )
    if turns:
        refs.append(
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.AUDIO,
                slot_index=1,
                input_path="zara.wav",
                speaker_key="zara",
                is_primary_voice=True,
                checksum="c" * 64,
            )
        )
    if case_id in ("P3", "P4"):
        refs.append(
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.AUDIO,
                slot_index=2,
                input_path="mo.wav",
                speaker_key="mo",
                is_primary_voice=True,
                checksum="c" * 64,
            )
        )

    # Profile selection is derived from the typed case authority: CONTINUE cases receive
    # the continuation workflow profile; START cases receive the start profile.
    # P4 has its own dedicated builder path and returns p_continue directly from there;
    # here we cover all remaining non-P8 cases generically.
    chosen_profile = p_continue if is_continue_case else p_start
    return clip, spec_to_use, packet, tuple(refs), chosen_profile


def _build_p8_chain_inputs(
    session: Session,
    stage: str = "A",
) -> tuple[Clip, ExecutableClipSpec, Any, tuple[ReferenceInjection, ...], Any]:
    """Builds inputs for the three distinct stages of the P8 Dialogue -> Silent -> Dialogue canonical chain."""
    cdef = QUALIFICATION_REGISTRY["P8"]
    _project, episode, beat, profiles = _seed_hierarchy(session, slug=f"p8-chain-{stage.lower()}")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)
    p_continue = next(p for p in profiles if p.mode == WorkflowMode.CONTINUE)

    if stage == "A":
        clip = Clip(
            episode_id=episode.id,
            act_id=beat.scene.act_id,
            scene_id=beat.scene_id,
            beat_id=beat.id,
            clip_index=1,
            status=ClipStatus.PROMPT_READY,
            purpose="P8 Chain Clip A: Dialogue entry",
        )
        session.add(clip)
        session.flush()

        turns = (
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="The tide has completely cleared the passage.",
                speech_rate=cdef.speech_rate,
            ),
        )
        spec = ClipSpec(
            purpose="P8 Chain Clip A: Dialogue entry",
            story_intent=cdef.emotion_intent,
            style="Stylized 3D animation, late afternoon light.",
            continuity="Maintain harbor dock continuity.",
            camera="Medium shot holding Zara framed against the harbor water.",
            actions="Zara stands by the harbor dock cleat, speaking while looking out toward the channel.",
            audio=cdef.audio_intent,
            ending_state="Zara finishes speaking at the harbor dock, lips closed.",
            bindings=(BINDING_ZARA,),
            dialogue_turns=turns,
            first_speaker="zara",
            last_speaker="zara",
        )
        spec_to_use = ExecutableClipSpec.model_validate(
            spec.model_dump() | {"proposal_sha256": "p" * 64, "compiled_authority_hash": "c" * 64}
        )
        packet = _make_story_packet(
            clip,
            valid_speakers=("zara",),
            effective_new_footage_sec=5.0,
            transition_mode=None,
        )
        refs: tuple[ReferenceInjection, ...] = (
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
        return clip, spec_to_use, packet, refs, p_start

    elif stage == "B":
        clip1 = Clip(
            episode_id=episode.id,
            act_id=beat.scene.act_id,
            scene_id=beat.scene_id,
            beat_id=beat.id,
            clip_index=1,
            status=ClipStatus.ACCEPTED,
            purpose="P8 Chain Clip A Predecessor",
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
            latent_path="/dev/null/synthetic_p8_clip1.safetensors",
            canonical_latent_path="/dev/null/synthetic_p8_clip1.safetensors",
            workflow_profile_id=p_start.id,
            workflow_profile_version=1,
            seed=8001,
            final_prompt="Clip 1 approved dialogue prompt",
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
            purpose="P8 Chain Clip B: Silent observation",
        )
        session.add(clip2)
        session.flush()

        spec = ClipSpec(
            purpose="P8 Chain Clip B: Silent observation",
            story_intent="quiet concentration, solemn vigilance",
            style="Stylized 3D animation, late afternoon light.",
            continuity="Maintain harbor dock continuity from Clip A.",
            camera="Slow camera pan right following Zara at the pier edge.",
            actions="Zara silently gazes out across the darkening harbor waters from the pier edge.",
            audio="Creaking timber, distant harbor wind, and gentle wave swells.",
            music_intent="Slow ambient cello drone.",
            ending_state="Zara gazes out into the gathering evening at pier edge, lips closed.",
            bindings=(BINDING_ZARA,),
            dialogue_turns=(),
        )
        spec_to_use = ExecutableClipSpec.model_validate(
            spec.model_dump() | {"proposal_sha256": "p" * 64, "compiled_authority_hash": "c" * 64}
        )
        packet = _make_story_packet(
            clip2,
            valid_speakers=(),
            effective_new_footage_sec=5.0,
            transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
            previous_ending=clip1.actual_ending_state_json,
        )
        refs = (
            ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="zara.png"),
        )
        return clip2, spec_to_use, packet, refs, p_continue

    elif stage == "C":
        clip1 = Clip(
            episode_id=episode.id,
            act_id=beat.scene.act_id,
            scene_id=beat.scene_id,
            beat_id=beat.id,
            clip_index=1,
            status=ClipStatus.ACCEPTED,
            purpose="P8 Chain Clip A Predecessor",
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
            latent_path="/dev/null/synthetic_p8_clip1.safetensors",
            canonical_latent_path="/dev/null/synthetic_p8_clip1.safetensors",
            workflow_profile_id=p_start.id,
            workflow_profile_version=1,
            seed=8001,
            final_prompt="Clip 1 approved dialogue prompt",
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
            status=ClipStatus.ACCEPTED,
            previous_canonical_clip_id=clip1.id,
            purpose="P8 Chain Clip B Predecessor",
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
            latent_path="/dev/null/synthetic_p8_clip2.safetensors",
            canonical_latent_path="/dev/null/synthetic_p8_clip2.safetensors",
            workflow_profile_id=p_continue.id,
            workflow_profile_version=1,
            seed=8002,
            final_prompt="Clip 2 silent prompt",
            clip_spec_json={"bindings": [BINDING_ZARA.model_dump(mode="json")], "dialogue_turns": []},
        )
        clip2.canonical_candidate = cand2
        session.add(cand2)
        session.flush()

        clip3 = Clip(
            episode_id=episode.id,
            act_id=beat.scene.act_id,
            scene_id=beat.scene_id,
            beat_id=beat.id,
            clip_index=3,
            status=ClipStatus.PROMPT_READY,
            previous_canonical_clip_id=clip2.id,
            purpose="P8 Chain Clip C: Dialogue resumes",
        )
        session.add(clip3)
        session.flush()

        turns = (
            DialogueTurn(
                order=1,
                speaker_key="zara",
                language="English",
                text="The outer beacon is relit.",
                speech_rate=cdef.speech_rate,
            ),
        )
        spec = ClipSpec(
            purpose="P8 Chain Clip C: Dialogue resumes",
            story_intent="resolute, composed",
            style="Stylized 3D animation, late afternoon light.",
            continuity="Maintain harbor dock continuity from Clip B.",
            camera="Medium shot tracking Zara as she turns back from the pier railing.",
            actions="Zara turns back from the pier railing as dialogue resumes.",
            audio="Harbor wind and gentle water lapping.",
            ending_state="Zara settles with closed lips.",
            bindings=(BINDING_ZARA,),
            dialogue_turns=turns,
            first_speaker="zara",
            last_speaker="zara",
        )
        spec_to_use = ExecutableClipSpec.model_validate(
            spec.model_dump() | {"proposal_sha256": "p" * 64, "compiled_authority_hash": "c" * 64}
        )
        packet = _make_story_packet(
            clip3,
            valid_speakers=("zara",),
            effective_new_footage_sec=5.0,
            transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
            previous_ending=clip2.actual_ending_state_json,
        )
        refs = (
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
        return clip3, spec_to_use, packet, refs, p_continue

    raise ValueError(f"Unknown P8 stage: {stage}")


def _build_p4_predecessor_inputs(
    session: Session,
) -> tuple[Clip, ExecutableClipSpec, Any, tuple[ReferenceInjection, ...], Any]:
    """Builds the predecessor segment (Segment 1, START) of the P4 DialogueArc."""
    cdef = QUALIFICATION_REGISTRY["P4"]
    _project, episode, beat, profiles = _seed_hierarchy(session, slug="p4-pred-real")
    p_start = next(p for p in profiles if p.mode == WorkflowMode.START)

    turns_p4 = (
        DialogueArcTurn(order=1, speaker_key="zara", text="The channel marker is gone."),
        DialogueArcTurn(order=2, speaker_key="mo", text="I noticed that at dawn."),
        DialogueArcTurn(order=3, speaker_key="zara", text="Did anyone report it to the harbor master?"),
        DialogueArcTurn(order=4, speaker_key="mo", text="The office was locked tight."),
        DialogueArcTurn(order=5, speaker_key="zara", text="Then we navigate by depth soundings alone."),
    )
    arc_plan = build_dialogue_arc_plan(
        continuation_id="p4-multi-arc",
        participants=("zara", "mo"),
        turns=turns_p4,
        relationship_progression="Cautious mutual reliance",
        effective_new_footage_sec=5.0,
    )

    clip1 = Clip(
        episode_id=episode.id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.PROMPT_READY,
        purpose="P4 Arc Predecessor (Segment 1)",
    )
    session.add(clip1)
    session.flush()

    plan_rec = materialize_dialogue_arc(
        session,
        project_id=_project.id,
        episode_id=episode.id,
        beat_id=beat.id,
        dramatic_unit_id="p4-unit",
        arc_plan=arc_plan,
        accepted_clip_count=0,
        beat_max_clip_budget=5,
    )
    seg1 = current_continuation_segment(session, plan_rec)
    seg1.clip_id = clip1.id
    seg1_turns = continuation_dialogue_turns(seg1, plan=plan_rec)

    turns = tuple(
        DialogueTurn(
            order=i,
            speaker_key=t["speaker_key"],
            language="English",
            text=t["text"],
            speech_rate=cdef.speech_rate,
            listener_behavior=(
                "Mo listens with closed lips."
                if t["speaker_key"] == "zara"
                else "Zara listens with closed lips."
            ),
        )
        for i, t in enumerate(seg1_turns, 1)
    )

    spec = ClipSpec(
        purpose=cdef.title,
        story_intent=cdef.emotion_intent,
        style="Stylized 3D animation, late afternoon light.",
        continuity="Maintain wheelhouse two-shot continuity across clips.",
        camera=cdef.camera_intent,
        actions=cdef.physical_action,
        audio=cdef.audio_intent,
        ending_state="Both settle with closed lips.",
        bindings=(BINDING_ZARA, BINDING_MO),
        dialogue_turns=turns,
        first_speaker=turns[0].speaker_key,
        last_speaker=turns[-1].speaker_key,
        silent_head_seconds=0.0,
        silent_tail_seconds=0.70,
    )
    spec_to_use = ExecutableClipSpec.model_validate(
        spec.model_dump() | {"proposal_sha256": "p" * 64, "compiled_authority_hash": "c" * 64}
    )
    packet = _make_story_packet(
        clip1,
        valid_speakers=("zara", "mo"),
        effective_new_footage_sec=6.0,
        transition_mode=None,
    )
    refs = (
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
    return clip1, spec_to_use, packet, refs, p_start


async def _run_single_trial(case_id: str, trial_idx: int) -> dict[str, Any]:
    """Execute a single real Qwen qualification trial through the production engine."""
    raw_provider = LlamaCppProvider(
        base_url="http://127.0.0.1:8080/v1",
        model_id="Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf",
    )
    telemetry_provider = TelemetryRecordingProvider(raw_provider)
    composer = LLMProviderPromptComposer(telemetry_provider)

    with Session(_engine) as session:
        clip, spec, packet, refs, profile = _build_case_inputs(case_id, session)
        seed = 1000 * trial_idx + int(case_id[1:])

        t0 = time.perf_counter()
        workflow_role = (
            WorkflowRole.CONTINUE
            if profile.mode == WorkflowMode.CONTINUE
            else WorkflowRole.START
        )
        req = await build_candidate_generation_request(
            clip_id=clip.id,
            workflow_profile_id=profile.id,
            spec=spec,
            seed=seed,
            output_prefix=f"projects/demo/video/{case_id.lower()}_t{trial_idx}",
            latent_prefix=f"projects/demo/latent/{case_id.lower()}_t{trial_idx}",
            references=refs,
            workflow_role=workflow_role,
            packet=packet,
            prompt_profile=H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
            v3_composer=composer,
            v3_composer_policy_text=COMPOSER_POLICY_TEXT,
            scene_transition_mode=packet.scene_transition_authority,
        )
        total_duration = time.perf_counter() - t0

        prompt = req.prompt
        gate_errors = evaluate_v3_final_prompt_gates(prompt)

        # Semantic gate assertions per case
        if case_id == "P1":
            assert "<d>[English] The tide has turned, clearing the deep harbor channel.</d>" in prompt
            assert prompt.count("<d>") == 1
        elif case_id == "P2":
            assert "<d>[English] First part of Zara's long navigation log.</d>" in prompt
            assert prompt.count("<d>") == 1
        elif case_id == "P3":
            assert prompt.count("<d>") == 3
            assert "Pins secure?" in prompt
            assert "All secure." in prompt
            assert "Cast off." in prompt
        elif case_id == "P4":
            assert prompt.count("<d>") == 1
            assert "Did anyone report it to the harbor master?" in prompt
            assert "The channel marker is gone." not in prompt
            assert "The office was locked tight." not in prompt
        elif case_id == "P5":
            assert "<d>[English] Heading west toward the open reef passage immediately.</d>" in prompt
            assert not re.search(r"\bmo\b", prompt, re.IGNORECASE)
            assert not re.search(r"\bboth\b", prompt, re.IGNORECASE)
        elif case_id == "P6":
            assert "<d>[English] The reef channel is clear and navigable now.</d>" in prompt
            assert "push-in" in prompt.lower() or "dolly" in prompt.lower() or "medium" in prompt.lower()
            assert "confidence" in prompt.lower() or "resolute" in prompt.lower() or "apprehension" in prompt.lower()
        elif case_id == "P7":
            assert "<d>" not in prompt
            assert "cello drone" in prompt.lower() or "chimes" in prompt.lower()
        elif case_id == "P8":
            assert "<d>[English] The tide has completely cleared the passage.</d>" in prompt
            assert not re.search(r"\bmo\b", prompt, re.IGNORECASE)
            assert not re.search(r"\bboth\b", prompt, re.IGNORECASE)
            assert "clip 1" not in prompt.lower()
            assert "clip 2" not in prompt.lower()
            assert "clip 3" not in prompt.lower()
        elif case_id == "P9":
            assert "<d>[English] The outer beacons are visible from this angle.</d>" in prompt
        elif case_id == "P10":
            assert "<d>[English] The lens mechanism is still in gear tonight.</d>" in prompt
        elif case_id == "P11":
            assert "<d>[English] Clear the starboard gangway.</d>" in prompt
            assert "<d>[English] Now stand by the mooring bitts.</d>" in prompt
            assert prompt.count("<d>") == 2
            assert tuple(turn.speaker_key for turn in spec.dialogue_turns) == ("zara", "mo")

        assert gate_errors == (), f"{case_id} trial {trial_idx} failed gate errors: {gate_errors}"

        # Collect call metrics
        calls = telemetry_provider.calls
        GLOBAL_CALL_METRICS.extend(calls)
        first_pass = len(calls) == 1
        trial_info = {
            "case_id": case_id,
            "trial_idx": trial_idx,
            "duration_sec": total_duration,
            "num_calls": len(calls),
            "first_pass": first_pass,
            "gate_errors": gate_errors,
            "passed": gate_errors == (),
            "total_tokens": sum(c.total_tokens for c in calls),
            "prompt_tokens": sum(c.prompt_tokens for c in calls),
            "completion_tokens": sum(c.completion_tokens for c in calls),
        }
        TRIAL_RESULTS.append(trial_info)
        return trial_info


# --------------------------------------------------------------------------
# Phase A: 11 cases (P1 through P11), 1 trial each
# --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("case_id", [f"P{i}" for i in range(1, 12)])
async def test_phase_a_single_case(case_id: str) -> None:
    res = await _run_single_trial(case_id, trial_idx=1)
    assert res["passed"] is True


# --------------------------------------------------------------------------
# Phase B: 15 additional trials (3 each for high-risk P3, P4, P6, P8, P11)
# --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("case_id", ["P3", "P4", "P6", "P8", "P11"])
@pytest.mark.parametrize("trial_idx", [2, 3, 4])
async def test_phase_b_stress_case(case_id: str, trial_idx: int) -> None:
    res = await _run_single_trial(case_id, trial_idx=trial_idx)
    assert res["passed"] is True


# --------------------------------------------------------------------------
# Summary Audit Test (Runs after all trials to assert aggregate gates)
# --------------------------------------------------------------------------


def test_qualification_telemetry_aggregate() -> None:
    """Audits the full suite of trials across Phase A and Phase B."""
    import statistics

    assert len(TRIAL_RESULTS) >= 26, f"Expected >= 26 trials, got {len(TRIAL_RESULTS)}"
    assert all(r["passed"] for r in TRIAL_RESULTS), "All trials must pass semantic gates"

    total_trials = len(TRIAL_RESULTS)
    total_calls = len(GLOBAL_CALL_METRICS)
    first_pass_count = sum(1 for r in TRIAL_RESULTS if r["first_pass"])
    first_pass_rate = first_pass_count / total_trials
    repair_attempt_count = sum(1 for r in TRIAL_RESULTS if not r["first_pass"])
    repair_success_count = sum(1 for r in TRIAL_RESULTS if not r["first_pass"] and r["passed"])
    repair_success_rate = (
        repair_success_count / repair_attempt_count if repair_attempt_count > 0 else 1.0
    )
    final_accepted_count = sum(1 for r in TRIAL_RESULTS if r["passed"])
    final_accepted_rate = final_accepted_count / total_trials

    latencies = sorted(r["duration_sec"] for r in TRIAL_RESULTS)
    median_latency = statistics.median(latencies)
    p95_idx = int(len(latencies) * 0.95)
    p95_latency = latencies[min(p95_idx, len(latencies) - 1)]

    total_input_tokens = sum(c.prompt_tokens for c in GLOBAL_CALL_METRICS)
    total_output_tokens = sum(c.completion_tokens for c in GLOBAL_CALL_METRICS)

    print("\n" + "=" * 60)
    print("R5 REAL-QWEN ZERO-H3 QUALIFICATION TELEMETRY AUDIT")
    print("=" * 60)
    print(f"TOTAL_CASE_TRIALS: {total_trials}")
    print(f"TOTAL_PROVIDER_CALLS: {total_calls}")
    print(f"FIRST_PASS_VALID_COUNT: {first_pass_count}")
    print(f"FIRST_PASS_VALID_RATE: {first_pass_rate:.2%}")
    print(f"REPAIR_ATTEMPT_COUNT: {repair_attempt_count}")
    print(f"REPAIR_SUCCESS_COUNT: {repair_success_count}")
    print(f"REPAIR_SUCCESS_RATE: {repair_success_rate:.2%}")
    print(f"FINAL_ACCEPTED_COUNT: {final_accepted_count}")
    print(f"FINAL_ACCEPTED_RATE: {final_accepted_rate:.2%}")
    print(f"MEDIAN_LATENCY_SECONDS: {median_latency:.2f}s")
    print(f"P95_LATENCY_SECONDS: {p95_latency:.2f}s")
    print(f"TOTAL_INPUT_TOKENS: {total_input_tokens}")
    print(f"TOTAL_OUTPUT_TOKENS: {total_output_tokens}")
    print("=" * 60 + "\n")

    assert first_pass_rate >= 0.80, f"Expected first-pass rate >= 80%, got {first_pass_rate:.1%}"
    assert final_accepted_rate == 1.0, f"Expected 100% final accepted rate, got {final_accepted_rate:.1%}"


def test_p8_chain_stages_structure() -> None:
    """Verifies that all three stages of the P8 chain fixture conform to authority rules."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        # Stage A: START, dialogue
        clip_a, spec_a, packet_a, refs_a, prof_a = _build_p8_chain_inputs(session, stage="A")
        assert clip_a.clip_index == 1
        assert prof_a.mode == WorkflowMode.START
        assert len(spec_a.dialogue_turns) == 1
        assert spec_a.dialogue_turns[0].speaker_key == "zara"
        assert len([r for r in refs_a if r.slot_kind == ReferenceSlotKind.AUDIO]) == 1
        assert packet_a.scene_transition_authority is None
        assert "mo" not in spec_a.actions.lower()
        assert "clip 1" not in spec_a.actions.lower()

        # Stage B: CONTINUE, silent
        clip_b, spec_b, packet_b, refs_b, prof_b = _build_p8_chain_inputs(session, stage="B")
        assert prof_b.mode == WorkflowMode.CONTINUE
        assert len(spec_b.dialogue_turns) == 0
        assert len([r for r in refs_b if r.slot_kind == ReferenceSlotKind.AUDIO]) == 0
        assert packet_b.scene_transition_authority == SceneTransitionMode.SAME_SCENE_CONTINUATION
        assert clip_b.previous_canonical_clip_id is not None
        assert resolve_continuation_source(session, clip_b).clip.clip_index == 1
        assert "mo" not in spec_b.actions.lower()

        # Stage C: CONTINUE, dialogue resumes
        clip_c, spec_c, packet_c, refs_c, prof_c = _build_p8_chain_inputs(session, stage="C")
        assert prof_c.mode == WorkflowMode.CONTINUE
        assert len(spec_c.dialogue_turns) == 1
        assert spec_c.dialogue_turns[0].speaker_key == "zara"
        assert len([r for r in refs_c if r.slot_kind == ReferenceSlotKind.AUDIO]) == 1
        assert packet_c.scene_transition_authority == SceneTransitionMode.SAME_SCENE_CONTINUATION
        assert clip_c.previous_canonical_clip_id is not None
        assert resolve_continuation_source(session, clip_c).clip.clip_index == 2
        assert "mo" not in spec_c.actions.lower()
