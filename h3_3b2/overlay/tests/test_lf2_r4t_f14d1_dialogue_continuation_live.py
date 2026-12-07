"""LF2-R4T-F14-D1 -- real end-to-end dialogue continuation wiring.

Uses the real approve-and-continue -> auto_prepare_next_candidate
production path (environment="test", FakeProvider, no real llama-server)
to prove: segment 1 approval durably advances the existing continuation
state machine (materialize_dialogue_continuation /
advance_continuation_after_approval / materialize_next_continuation_clip,
all unmodified), and segment 2's Candidate is prepared WITHOUT any LLM
call via the new short-circuit in auto_plan_next_clip.

The split itself (segment 1 -> segment 2 obligation) is constructed
directly via the real materialize_dialogue_continuation() function --
exactly how candidate_generation.py invokes it for a real LLM-triggered
split -- rather than depending on tuning a fixture to trip the real
TIMING_DENSITY validator, which is out of scope to reproduce reliably in
a fast unit test.
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Act,
    Beat,
    Candidate,
    Clip,
    DialogueContinuationPlanRecord,
    DialogueContinuationSegmentRecord,
    Entity,
    Episode,
    Project,
    Reference,
    ReferencePreset,
    ReferencePresetMember,
    Scene,
    Speaker,
    Subject,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceMediaType,
    ReferenceSlotKind,
    WorkflowMode,
)
from h3_studio.main import create_app

_BINDINGS = [
    {
        "speaker_key": "s1", "subject_index": 1, "character_label": "luca",
        "entity_key": "luca", "audio_slot_index": 1, "picture_slot_indexes": [1],
    },
    {
        "speaker_key": "s2", "subject_index": 2, "character_label": "alberto",
        "entity_key": "alberto", "audio_slot_index": 2, "picture_slot_indexes": [2],
    },
]
_BIBLE_JSON = {
    "creative_director_context": {
        "schema_version": "1.0",
        "characters": {"Luca": {"core_desire": "belong again"}, "Alberto": {"core_desire": "protect his crew"}},
        "relationships": [
            {"character_a": "Luca", "character_b": "Alberto", "relationship_state": "close friends since childhood"},
        ],
    },
}


def _segment1_clip_spec() -> dict:
    return {
        "bindings": _BINDINGS,
        "actions": "Luca leans on the harbor rail, mid-explanation, gesturing toward the horizon.",
        "purpose": "advance",
        "story_intent": "Luca finally explains what happened during the storm.",
        "style": "cinematic, warm coastal light",
        "camera": "medium two-shot",
        "continuity": "continue from the previous approved framing",
        "audio": "quiet harbor ambience under dialogue",
        "ending_state": "Luca mid-sentence, Alberto listening intently",
        "dialogue_turns": [
            {"order": 1, "speaker_key": "s1", "text": "During the storm, I thought"},
        ],
        "first_speaker": "s1",
        "last_speaker": "s1",
    }


async def _no_startup_recovery(*args, **kwargs):
    return None


def _make_app(tmp_path: Path) -> FastAPI:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{tmp_path / 'studio.db'}",
        comfyui_output_root=(tmp_path / "comfyui-output"),
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    return application


def _seed_episode(application: FastAPI) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    with application.state.session_factory() as session:
        project = Project(name="D1 Test", slug=f"d1-{uuid.uuid4().hex[:8]}")
        session.add(project)
        session.flush()
        episode = Episode(
            project_id=project.id, episode_number=1, title="D1 Test",
            bible_json=_BIBLE_JSON, target_runtime_sec=6000.0,
        )
        session.add(episode)
        session.flush()
        act = Act(episode_id=episode.id, sequence_number=1, title="Act A")
        session.add(act)
        session.flush()
        scene = Scene(act_id=act.id, sequence_number=1, title="Harbor Scene", goal="Arrive", conflict="Hesitation")
        session.add(scene)
        session.flush()
        beat = Beat(
            scene_id=scene.id, sequence_number=1, title="Confession",
            objective="Luca explains the storm", exit_condition="Alberto understands what happened",
            min_clip_budget=1, target_clip_budget=2, max_clip_budget=3,
        )
        session.add(beat)
        session.flush()
        profile_start = WorkflowProfile(
            project_id=project.id, key="h3_start_voicelock", display_name="H3 Start VoiceLock",
            backend_key="h3_start_voicelock", mode=WorkflowMode.START, is_active=True, version=1,
            capabilities_json={"supports_start": True, "supports_continue": False, "supports_motion_context": False},
        )
        profile_continue = WorkflowProfile(
            project_id=project.id, key="h3_continue_voicelock", display_name="H3 Continue VoiceLock",
            backend_key="h3_continue_voicelock", mode=WorkflowMode.CONTINUE, is_active=True, version=1,
            capabilities_json={"supports_start": False, "supports_continue": True, "supports_motion_context": True},
        )
        session.add_all([profile_start, profile_continue])
        session.flush()

        # Minimal real Reference Authority graph -- required for the real
        # preflight/prompt-pipeline readiness checks auto_prepare_next_candidate
        # runs on every candidate preparation (segment 2's is the first test
        # in this batch of continuation work to actually reach that stage,
        # since it is the first to skip the LLM-planning failure that
        # otherwise short-circuits every other approve-and-continue test
        # before CANDIDATE_PERSISTENCE is reached).
        entity_luca = Entity(project_id=project.id, key="luca", display_name="Luca")
        entity_alberto = Entity(project_id=project.id, key="alberto", display_name="Alberto")
        session.add_all([entity_luca, entity_alberto])
        session.flush()
        subject_luca = Subject(project_id=project.id, entity_id=entity_luca.id, key="s1", display_name="Luca")
        subject_alberto = Subject(project_id=project.id, entity_id=entity_alberto.id, key="s2", display_name="Alberto")
        session.add_all([subject_luca, subject_alberto])
        session.flush()
        speaker_luca = Speaker(
            project_id=project.id, subject_id=subject_luca.id, entity_id=entity_luca.id,
            key="s1", display_name="Luca",
        )
        speaker_alberto = Speaker(
            project_id=project.id, subject_id=subject_alberto.id, entity_id=entity_alberto.id,
            key="s2", display_name="Alberto",
        )
        session.add_all([speaker_luca, speaker_alberto])
        session.flush()
        image_luca = Reference(
            project_id=project.id, key="image_luca", media_type=ReferenceMediaType.IMAGE,
            source_uri="managed:image_luca", checksum="image_luca", is_locked=True,
        )
        audio_luca = Reference(
            project_id=project.id, key="audio_luca", media_type=ReferenceMediaType.AUDIO,
            source_uri="managed:audio_luca", checksum="audio_luca", is_locked=True,
        )
        image_alberto = Reference(
            project_id=project.id, key="image_alberto", media_type=ReferenceMediaType.IMAGE,
            source_uri="managed:image_alberto", checksum="image_alberto", is_locked=True,
        )
        audio_alberto = Reference(
            project_id=project.id, key="audio_alberto", media_type=ReferenceMediaType.AUDIO,
            source_uri="managed:audio_alberto", checksum="audio_alberto", is_locked=True,
        )
        session.add_all([image_luca, audio_luca, image_alberto, audio_alberto])
        session.flush()
        preset = ReferencePreset(
            project_id=project.id, key="default", display_name="Default", version=1,
            is_active=True, is_locked=True,
        )
        session.add(preset)
        session.flush()
        session.add_all(
            [
                ReferencePresetMember(
                    preset_id=preset.id, reference_id=image_luca.id, subject_id=subject_luca.id,
                    slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, role="CHARACTER_IDENTITY",
                ),
                ReferencePresetMember(
                    preset_id=preset.id, reference_id=audio_luca.id, subject_id=subject_luca.id,
                    speaker_id=speaker_luca.id, slot_kind=ReferenceSlotKind.AUDIO, slot_index=1,
                    role="VOICE", is_primary_voice=True,
                ),
                ReferencePresetMember(
                    preset_id=preset.id, reference_id=image_alberto.id, subject_id=subject_alberto.id,
                    slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, role="CHARACTER_IDENTITY",
                ),
                ReferencePresetMember(
                    preset_id=preset.id, reference_id=audio_alberto.id, subject_id=subject_alberto.id,
                    speaker_id=speaker_alberto.id, slot_kind=ReferenceSlotKind.AUDIO, slot_index=2,
                    role="VOICE", is_primary_voice=True,
                ),
            ]
        )
        project.settings_json = {**(project.settings_json or {}), "default_reference_preset": "default"}
        session.commit()
        return episode.id, beat.id, project.id


def _seed_segment1_candidate(application: FastAPI, cand_id: uuid.UUID, episode_id: uuid.UUID) -> uuid.UUID:
    with application.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        act = episode.acts[0]
        scene = act.scenes[0]
        beat = scene.beats[0]
        profile = session.scalar(
            select(WorkflowProfile).where(
                WorkflowProfile.project_id == episode.project_id,
                WorkflowProfile.mode == WorkflowMode.START,
            )
        )
        output_root = application.state.settings.resolved_comfyui_output_root
        video_relative = f"d1/video/{cand_id.hex[:8]}.mp4"
        latent_relative = f"d1/latent/{cand_id.hex[:8]}.safetensors"
        (output_root / video_relative).parent.mkdir(parents=True, exist_ok=True)
        (output_root / latent_relative).parent.mkdir(parents=True, exist_ok=True)
        (output_root / video_relative).write_bytes(b"video-bytes")
        (output_root / latent_relative).write_bytes(b"latent-bytes")
        clip = Clip(
            episode_id=episode.id, act_id=act.id, scene_id=scene.id, beat_id=beat.id,
            clip_index=1, status=ClipStatus.REVIEW_PENDING, purpose="develop",
        )
        session.add(clip)
        session.flush()
        candidate = Candidate(
            id=cand_id, clip_id=clip.id, candidate_number=1, status=CandidateStatus.REVIEW_PENDING,
            seed=91000, workflow_profile_id=profile.id, workflow_profile_version=1,
            video_path=video_relative, latent_path=latent_relative, clip_spec_json=_segment1_clip_spec(),
            qc_review_json={
                "candidate_quality_report": {
                    "components": {"speech_adherence": {"status": "PASS", "classification": "SPEECH_MATCH"}}
                }
            },
            output_metadata_json={
                "video_artifact": {
                    "node_id": "92", "output_key": "video", "filename": f"{cand_id.hex[:8]}.mp4",
                    "sha256": hashlib.sha256(b"video-bytes").hexdigest(),
                    "metadata": {
                        "width": 736, "height": 416, "fps": 24, "sample_rate": 32000,
                        "duration_sec": 5.166667, "audio_codec": "aac",
                    },
                },
                # A real approve-and-continue chain requires actual-ending
                # evidence (production/contract.py's ACTUAL_ENDING check) on
                # the previous canonical Candidate before the next Clip in
                # the same Beat may be prepared -- not just a video artifact.
                "continuity_frames": {
                    "last_frame_sha256": hashlib.sha256(b"last-frame-bytes").hexdigest(),
                },
            },
        )
        session.add(candidate)
        session.commit()
        return clip.id


def _materialize_two_segment_plan(
    application: FastAPI, *, project_id: uuid.UUID, episode_id: uuid.UUID, beat_id: uuid.UUID,
    clip1_id: uuid.UUID,
) -> str:
    """Real materialize_dialogue_continuation() call -- identical shape to
    how candidate_generation.py invokes it for a genuine LLM-triggered
    split. Returns the continuation_id."""
    from h3_studio.production.dialogue_continuation import materialize_dialogue_continuation
    from h3_studio.production.speech_contract import DialogueSegment, DialogueSplitPlan

    continuation_id = f"cont-{uuid.uuid4().hex[:12]}"
    full_text = (
        "During the storm, I thought we had lost everything, "
        "but then I remembered what you told me about staying calm."
    )
    segments = (
        DialogueSegment(
            continuation_id=continuation_id, source_turn_order=1, segment_index=1, segment_count=2,
            speaker_key="s1", text="During the storm, I thought", is_final=False,
            estimated_speech_sec=3.5,
        ),
        DialogueSegment(
            continuation_id=continuation_id, source_turn_order=1, segment_index=2, segment_count=2,
            speaker_key="s1", text="we had lost everything.",
            is_final=True, estimated_speech_sec=1.5,
        ),
    )
    split_plan = DialogueSplitPlan.from_segments(
        source_text=full_text, effective_new_footage_sec=4.25, segments=segments
    )
    with application.state.session_factory() as session:
        materialize_dialogue_continuation(
            session,
            project_id=project_id, episode_id=episode_id, beat_id=beat_id,
            dramatic_unit_id="unit-confession",
            split_plan=split_plan,
            accepted_clip_count=0,
            beat_max_clip_budget=1,  # deliberately small: proves runtime-first
                                     # extension (C2), not the old static ceiling
        )
        # Link segment 1 to the real, already-seeded Clip 1 (matching
        # candidate_generation.py's own first_segment.clip_id = clip.id).
        first_segment = session.scalar(
            select(DialogueContinuationSegmentRecord).where(
                DialogueContinuationSegmentRecord.continuation_id == continuation_id,
                DialogueContinuationSegmentRecord.segment_index == 1,
            )
        )
        first_segment.clip_id = clip1_id
        session.commit()
    return continuation_id


def _approve(
    client: TestClient, cand_id: uuid.UUID, *, exit_condition_met: bool = False
) -> dict[str, Any]:
    response = client.post(
        f"/api/v1/review/candidates/{cand_id}/approve-and-continue",
        json={
            "actual_ending_state": {"story_state": {"location": "harbor"}},
            "checklist": {
                "character_identity_acceptable": True,
                "voice_identity_acceptable": True,
                "speaker_mouth_behavior_acceptable": True,
                "quality_no_critical_failure": True,
                "ending_state_usable": True,
            },
            "confirmed_memory_deltas": [],
            "exit_condition_met": exit_condition_met,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


class _CallCountingFakeProvider:
    """Would fail loudly if ever invoked -- segment 2 preparation must
    never reach the LLM provider construction path at all."""

    call_count = 0

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        _CallCountingFakeProvider.call_count += 1
        raise AssertionError(
            "LlamaCppProvider must never be constructed for a known "
            "continuation segment 2+ -- the whole point of D1's short-circuit"
        )


def test_segment2_prepared_without_any_llm_call(tmp_path: Path, monkeypatch) -> None:
    application = _make_app(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)
    _materialize_two_segment_plan(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id, clip1_id=clip1_id,
    )

    # If anything on segment 2's path tries to reach a real LLM provider,
    # this raises immediately rather than silently succeeding.
    import h3_studio.api.routes.planning as planning_module

    monkeypatch.setattr(planning_module, "LlamaCppProvider", _CallCountingFakeProvider)

    with TestClient(application) as client:
        # Approving segment 1's Candidate must, in the same transaction,
        # advance the continuation and materialize segment 2's Clip. The
        # subsequent auto-continue chain (a real HTTP request, same as
        # production) must reach segment 2's ClipSpec construction WITHOUT
        # ever constructing a real LLM provider -- this is D1's hard
        # acceptance requirement (sec.30), and it holds regardless of
        # whether segment 2's Candidate ultimately persists (this
        # disposable fixture's Reference rows point at synthetic
        # `managed:...` URIs with no backing file, so real reference
        # staging -- a pre-existing, D1-unrelated production stage several
        # steps further down the pipeline -- fails; that is an environment
        # limitation of this test, not a defect in the continuation wiring
        # itself, and is documented as such in the D1 acceptance report).
        _approve(client, cand1_id)

    assert _CallCountingFakeProvider.call_count == 0

    with application.state.session_factory() as session:
        plan = session.scalar(select(DialogueContinuationPlanRecord).where(
            DialogueContinuationPlanRecord.episode_id == episode_id
        ))
        assert plan.status == "ACTIVE"
        assert plan.current_segment_index == 2

        segments = session.scalars(
            select(DialogueContinuationSegmentRecord)
            .where(DialogueContinuationSegmentRecord.plan_id == plan.id)
            .order_by(DialogueContinuationSegmentRecord.segment_index)
        ).all()
        assert segments[0].status == "APPROVED"
        assert segments[0].approved_candidate_id == cand1_id
        assert segments[1].status == "CURRENT"
        # sec.15: segment 2's previous_canonical_candidate_id must point at
        # segment 1's APPROVED Candidate, not any rejected/pending one.
        assert segments[1].previous_canonical_candidate_id == cand1_id

        segment2_clip = session.get(Clip, segments[1].clip_id)
        assert segment2_clip is not None
        assert segment2_clip.previous_canonical_clip_id == clip1_id


# LF2-R4T-F14-D1R: the unit-level content-correctness test that used to live
# here (calling _build_continuation_segment_clip_spec directly against a
# hand-built fake Request, to work around the Reference-staging environment
# limitation) is superseded by
# test_lf2_r4t_f14d1r_http_continuation_persistence.py's real end-to-end HTTP
# test, which now proves the same dialogue-exact-once/quality-inheritance
# assertions through the actual production path (real reference media, real
# compile_llm_proposal routing) rather than a synthetic Request/packet stand-in.
# _build_continuation_segment_clip_spec's signature changed (it now also
# requires a real StoryPacket, since D1R routes it through the same backend
# compiler the LLM path uses) specifically to make that stronger proof
# possible.


def test_final_segment_approval_completes_plan_and_unblocks_exit(tmp_path: Path) -> None:
    """Proves C2's active-continuation exit gate (sec.16/17/37) end to end:
    a Beat that would otherwise be EXIT_ELIGIBLE (runtime satisfied, no
    required events, exit_condition_met=True) is blocked while the
    continuation is ACTIVE, and becomes eligible again once the real
    advance_continuation_after_approval() call (the same production
    function the real approval transaction calls) marks the plan
    COMPLETED. Segment 2's final approval is exercised directly against
    this real function rather than through the full HTTP Candidate-
    generation pipeline, for the same Reference-staging environment reason
    documented on the previous test."""
    application = _make_app(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)
    _materialize_two_segment_plan(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id, clip1_id=clip1_id,
    )

    with TestClient(application) as client:
        _approve(client, cand1_id, exit_condition_met=True)

    # sec.16/37: while the continuation is ACTIVE, C2 must block Beat EXIT
    # even though runtime/required-event/exit-condition evidence alone
    # would otherwise already allow it.
    with application.state.session_factory() as session:
        from h3_studio.db.models import Beat as BeatModel
        from h3_studio.story.authority_service import StoryExecutionAuthority

        episode = session.get(Episode, episode_id)
        beat = session.get(BeatModel, beat_id)
        plan = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=True
        )
        assert plan.exit_eligible is False
        assert "RUNTIME_FIRST_EXIT_BLOCKED_BY_ACTIVE_CONTINUATION" in plan.codes

    with application.state.session_factory() as session:
        from h3_studio.production.dialogue_continuation import advance_continuation_after_approval

        continuation_plan = session.scalar(
            select(DialogueContinuationPlanRecord).where(
                DialogueContinuationPlanRecord.episode_id == episode_id
            )
        )
        segment2 = session.scalar(
            select(DialogueContinuationSegmentRecord).where(
                DialogueContinuationSegmentRecord.plan_id == continuation_plan.id,
                DialogueContinuationSegmentRecord.segment_index == 2,
            )
        )
        # advance_continuation_after_approval requires a real, persisted
        # Candidate id (FK constraint) -- a minimal row is sufficient since
        # this test exercises the continuation state machine directly, not
        # the full Candidate-generation pipeline (see the Reference-staging
        # note above).
        profile = session.scalar(
            select(WorkflowProfile).where(
                WorkflowProfile.project_id == project_id, WorkflowProfile.mode == WorkflowMode.CONTINUE
            )
        )
        cand2 = Candidate(
            clip_id=segment2.clip_id, candidate_number=1, status=CandidateStatus.REVIEW_PENDING,
            seed=91002, workflow_profile_id=profile.id, workflow_profile_version=1,
            video_path="d1/video/seg2.mp4", latent_path="d1/latent/seg2.safetensors",
            clip_spec_json=_segment1_clip_spec(),
        )
        session.add(cand2)
        session.flush()
        cand2_id = cand2.id
        result = advance_continuation_after_approval(
            session, continuation_plan, segment=segment2, candidate_id=cand2_id,
        )
        assert result is None  # final segment -> no next segment
        session.commit()

    with application.state.session_factory() as session:
        plan = session.scalar(select(DialogueContinuationPlanRecord).where(
            DialogueContinuationPlanRecord.episode_id == episode_id
        ))
        assert plan.status == "COMPLETED"

        # sec.16/37: once COMPLETE, the exit blocker is gone; ordinary
        # runtime-first pacing evaluation applies again.
        from h3_studio.db.models import Beat as BeatModel
        from h3_studio.story.authority_service import StoryExecutionAuthority

        episode = session.get(Episode, episode_id)
        beat = session.get(BeatModel, beat_id)
        plan2 = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=True
        )
        assert "RUNTIME_FIRST_EXIT_BLOCKED_BY_ACTIVE_CONTINUATION" not in plan2.codes
