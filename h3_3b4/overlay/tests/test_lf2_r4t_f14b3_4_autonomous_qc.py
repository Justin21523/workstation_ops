"""LF2-R4T-F14-B3-4 -- 12-Clip cumulative real-API canonical memory lifecycle
acceptance, plus replay-equivalence and StoryLedger/StoryMemory consistency
re-checks at that depth. Disposable per-test SQLite database; never touches
the real Luca episode. Reuses the exact fixture pattern established in
test_lf2_r4t_f14b3_3_planner_roundtrip.py (same disposable Act/Scene/Beat/
Project/Episode seed helpers, same real /review/candidates/{id}/approve-and-
continue route), extended to a full acquire -> correct -> resolve lifecycle
across knowledge, relationship, promise, world fact, thread, and callback.
"""

from __future__ import annotations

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
    Episode,
    Project,
    Scene,
    StoryEvent,
    WorkflowProfile,
)
from h3_studio.domain.enums import CandidateStatus, ClipStatus, StoryEventType, WorkflowMode
from h3_studio.main import create_app
from h3_studio.planning.schemas import StoryPacket
from h3_studio.story.events import replay_story_projection
from h3_studio.story.packet import build_planner_input_payload, build_story_packet_context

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
_CLIP_SPEC_JSON = {
    "bindings": _BINDINGS,
    "actions": "Luca and Alberto stand at the harbor rail, talking quietly.",
    "dialogue_turns": [
        {"order": 1, "speaker_key": "s1", "text": "We should talk about tonight."},
        {"order": 2, "speaker_key": "s2", "text": "Alright."},
    ],
}
_BIBLE_JSON = {
    "creative_director_context": {
        "schema_version": "1.0",
        "characters": {
            "Luca": {"core_desire": "belong again"},
            "Alberto": {"core_desire": "protect his crew"},
        },
        "relationships": [
            {"character_a": "Luca", "character_b": "Alberto", "relationship_state": "close friends since childhood"},
        ],
    },
}


async def _no_startup_recovery(*args, **kwargs):
    return None


def _make_app(tmp_path: Path) -> FastAPI:
    database_path = tmp_path / "studio.db"
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{database_path}",
        comfyui_output_root=(tmp_path / "comfyui-output"),
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    return application


def _seed_episode(application: FastAPI) -> uuid.UUID:
    """A single Beat sized to fit all 12 Clips without exit-condition
    handling entering scope (out of scope for B3-4's memory-lifecycle
    focus)."""
    with application.state.session_factory() as session:
        project = Project(name="F14-B3-4 Test Project", slug=f"b3-4-test-{uuid.uuid4().hex[:8]}")
        session.add(project)
        session.flush()
        episode = Episode(project_id=project.id, episode_number=1, title="F14-B3-4 Test", bible_json=_BIBLE_JSON)
        session.add(episode)
        session.flush()
        act = Act(episode_id=episode.id, sequence_number=1, title="Act A")
        session.add(act)
        session.flush()
        scene = Scene(act_id=act.id, sequence_number=1, title="Harbor Scene", goal="Arrive", conflict="Hesitation")
        session.add(scene)
        session.flush()
        beat = Beat(
            scene_id=scene.id, sequence_number=1, title="Arrival",
            objective="Move toward town", exit_condition="Luca decides to continue toward town",
            min_clip_budget=1, target_clip_budget=12, max_clip_budget=20,
        )
        session.add(beat)
        session.flush()
        profile = WorkflowProfile(
            project_id=project.id, key="h3_start_voicelock", display_name="H3 Start VoiceLock",
            backend_key="h3_start_voicelock", mode=WorkflowMode.START, is_active=True, version=1,
        )
        session.add(profile)
        session.commit()
        return episode.id


def _seed_candidate(application: FastAPI, cand_id: uuid.UUID, episode_id: uuid.UUID, clip_index: int) -> None:
    with application.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        act = episode.acts[0]
        scene = act.scenes[0]
        beat = scene.beats[0]
        profile = session.scalar(select(WorkflowProfile).where(WorkflowProfile.project_id == episode.project_id))
        output_root = application.state.settings.resolved_comfyui_output_root
        video_relative = f"b3-4/video/{cand_id.hex[:8]}.mp4"
        latent_relative = f"b3-4/latent/{cand_id.hex[:8]}.safetensors"
        (output_root / video_relative).parent.mkdir(parents=True, exist_ok=True)
        (output_root / latent_relative).parent.mkdir(parents=True, exist_ok=True)
        (output_root / video_relative).write_bytes(b"video-bytes")
        (output_root / latent_relative).write_bytes(b"latent-bytes")

        previous_canonical_clip_id = episode.last_canonical_clip_id if clip_index > 1 else None
        clip = Clip(
            episode_id=episode.id, act_id=act.id, scene_id=scene.id, beat_id=beat.id,
            clip_index=clip_index, status=ClipStatus.REVIEW_PENDING, purpose="develop",
            previous_canonical_clip_id=previous_canonical_clip_id,
        )
        session.add(clip)
        session.flush()
        candidate = Candidate(
            id=cand_id, clip_id=clip.id, candidate_number=1, status=CandidateStatus.REVIEW_PENDING,
            seed=61000 + clip_index, workflow_profile_id=profile.id, workflow_profile_version=1,
            video_path=video_relative, latent_path=latent_relative, clip_spec_json=_CLIP_SPEC_JSON,
            qc_review_json={
                "candidate_quality_report": {
                    "components": {"speech_adherence": {"status": "PASS", "classification": "NO_SPEECH"}}
                }
            },
            output_metadata_json={
                "video_artifact": {
                    "node_id": "92", "output_key": "video", "filename": f"{cand_id.hex[:8]}.mp4",
                    "metadata": {
                        "width": 736, "height": 416, "fps": 24, "sample_rate": 32000,
                        "duration_sec": 5.166667, "audio_codec": "aac",
                    },
                }
            },
        )
        session.add(candidate)
        session.commit()


def _approve(client: TestClient, cand_id: uuid.UUID, *, confirmed_memory_deltas: list[dict[str, Any]]):
    return client.post(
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
            "confirmed_memory_deltas": confirmed_memory_deltas,
        },
    )


def _next_planner_payload(application: FastAPI, episode_id: uuid.UUID) -> dict[str, Any]:
    with application.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        context = build_story_packet_context(episode, runtime_first_enabled=True)
        packet = StoryPacket.model_validate(context)
        return build_planner_input_payload(packet, creative_direction="")


def _stable_id_for(application: FastAPI, episode_id: uuid.UUID, kind: str, *, occurrence: int = 0) -> str:
    """Look up the real backend-stamped stable_id for the occurrence-th
    (0-indexed, in event order) confirmed delta of the given kind -- exactly
    how a real reviewer UI would resolve which item to target for
    UPDATE/RETRACT, never by inventing an id."""
    with application.state.session_factory() as session:
        events = session.scalars(
            select(StoryEvent)
            .where(StoryEvent.episode_id == episode_id)
            .where(StoryEvent.event_type == StoryEventType.MEMORY_DELTA_CONFIRMED)
            .order_by(StoryEvent.sequence_number)
        ).all()
        matches = [e.payload_json["stable_id"] for e in events if e.payload_json["delta"]["kind"] == kind]
        return matches[occurrence]


def test_twelve_clip_cumulative_memory_lifecycle(tmp_path: Path) -> None:
    """The full LF2-R4T-F14-B3-4 sec.22 acceptance sequence: knowledge
    acquired -> relationship tension -> promise created -> world fact
    established -> thread opened -> callback setup -> knowledge corrected ->
    promise fulfilled -> relationship reconciled -> world fact corrected ->
    thread resolved -> callback payoff, each through the real approval API,
    with Planner-visible current-state checkpoints along the way."""
    application = _make_app(tmp_path)
    episode_id = _seed_episode(application)

    with TestClient(application) as client:
        # Clip 1: knowledge acquired.
        cand1 = uuid.uuid4()
        _seed_candidate(application, cand1, episode_id, clip_index=1)
        r1 = _approve(client, cand1, confirmed_memory_deltas=[{
            "kind": "KNOWLEDGE_DELTA", "operation": "CREATE", "entity_key": "alberto",
            "epistemic_status": "MISTAKEN", "fact_summary": "Alberto believes Marco is still at sea",
            "evidence_source": "DIALOGUE_TURN", "evidence_detail": "Clip 1 dialogue",
            "evidence_dialogue_turn_order": 1,
        }])
        assert r1.status_code == 200, r1.text

        # Clip 2: relationship tension established.
        cand2 = uuid.uuid4()
        _seed_candidate(application, cand2, episode_id, clip_index=2)
        r2 = _approve(client, cand2, confirmed_memory_deltas=[{
            "kind": "RELATIONSHIP_DELTA", "entity_a": "luca", "entity_b": "alberto",
            "resulting_current_tension": "Alberto is quietly unsettled by Luca's silence",
            "evidence_source": "DIALOGUE_TURN", "evidence_detail": "Clip 2 dialogue",
            "evidence_dialogue_turn_order": 1,
        }])
        assert r2.status_code == 200, r2.text

        # Clip 3: promise created.
        cand3 = uuid.uuid4()
        _seed_candidate(application, cand3, episode_id, clip_index=3)
        r3 = _approve(client, cand3, confirmed_memory_deltas=[{
            "kind": "PROMISE_DELTA", "operation": "CREATE", "speaker": "luca", "target": "alberto",
            "content": "show the telescope tonight", "evidence_source": "DIALOGUE_TURN",
            "evidence_detail": "Clip 3 dialogue", "evidence_dialogue_turn_order": 1,
        }])
        assert r3.status_code == 200, r3.text

        # Clip 4: world fact established.
        cand4 = uuid.uuid4()
        _seed_candidate(application, cand4, episode_id, clip_index=4)
        r4 = _approve(client, cand4, confirmed_memory_deltas=[{
            "kind": "WORLD_FACT_DELTA", "operation": "CREATE", "fact_summary": "The harbor tariffs changed",
            "evidence_source": "APPROVED_ACTION", "evidence_detail": "notice board shown in the approved render",
        }])
        assert r4.status_code == 200, r4.text

        # Clip 5: thread opened.
        cand5 = uuid.uuid4()
        _seed_candidate(application, cand5, episode_id, clip_index=5)
        r5 = _approve(client, cand5, confirmed_memory_deltas=[{
            "kind": "THREAD_DELTA", "operation": "CREATE", "summary": "Why did Luca really leave home?",
            "evidence_source": "REVIEWER_CONFIRMATION", "evidence_detail": "reviewer judgment call",
        }])
        assert r5.status_code == 200, r5.text

        # Clip 6: callback setup.
        cand6 = uuid.uuid4()
        _seed_candidate(application, cand6, episode_id, clip_index=6)
        r6 = _approve(client, cand6, confirmed_memory_deltas=[{
            "kind": "CALLBACK_DELTA", "operation": "CREATE", "setup_summary": "Luca mentions the old radio",
            "evidence_source": "DIALOGUE_TURN", "evidence_detail": "Clip 6 dialogue",
            "evidence_dialogue_turn_order": 1,
        }])
        assert r6.status_code == 200, r6.text

        # Checkpoint A (after Clip 6): all six categories are simultaneously
        # active in the Planner-visible projection.
        mid_payload = _next_planner_payload(application, episode_id)
        mid_characters = mid_payload["creative_authority"]["characters_relationships_world"]["characters"]
        mid_durable = mid_payload["canonical_reality"]["durable_memory"]
        assert mid_characters["Alberto"]["canonical_current_state"]["knowledge"] == [
            {"epistemic_status": "MISTAKEN", "fact_summary": "Alberto believes Marco is still at sea"}
        ]
        assert len(mid_durable["open_promises"]) == 1
        assert len(mid_durable["world_facts"]) == 1
        assert len(mid_durable["unresolved_threads"]) == 1
        assert len(mid_durable["open_callbacks"]) == 1

        knowledge_target = _stable_id_for(application, episode_id, "KNOWLEDGE_DELTA", occurrence=0)
        promise_target = _stable_id_for(application, episode_id, "PROMISE_DELTA", occurrence=0)
        fact_target = _stable_id_for(application, episode_id, "WORLD_FACT_DELTA", occurrence=0)
        thread_target = _stable_id_for(application, episode_id, "THREAD_DELTA", occurrence=0)
        callback_target = _stable_id_for(application, episode_id, "CALLBACK_DELTA", occurrence=0)

        # Clip 7: knowledge corrected.
        cand7 = uuid.uuid4()
        _seed_candidate(application, cand7, episode_id, clip_index=7)
        r7 = _approve(client, cand7, confirmed_memory_deltas=[{
            "kind": "KNOWLEDGE_DELTA", "operation": "UPDATE", "target_stable_id": knowledge_target,
            "entity_key": "alberto",
            "epistemic_status": "KNOWS_TRUE", "fact_summary": "Alberto now knows Marco is back in port",
            "evidence_source": "REVIEWER_CONFIRMATION", "evidence_detail": "reviewer judgment call",
        }])
        assert r7.status_code == 200, r7.text

        # Clip 8: promise fulfilled.
        cand8 = uuid.uuid4()
        _seed_candidate(application, cand8, episode_id, clip_index=8)
        r8 = _approve(client, cand8, confirmed_memory_deltas=[{
            "kind": "PROMISE_DELTA", "operation": "UPDATE", "target_stable_id": promise_target,
            "resolution_status": "FULFILLED", "evidence_source": "ACTUAL_ENDING",
            "evidence_detail": "telescope shown on screen",
        }])
        assert r8.status_code == 200, r8.text

        # Clip 9: relationship reconciled.
        cand9 = uuid.uuid4()
        _seed_candidate(application, cand9, episode_id, clip_index=9)
        r9 = _approve(client, cand9, confirmed_memory_deltas=[{
            "kind": "RELATIONSHIP_DELTA", "entity_a": "luca", "entity_b": "alberto",
            "resulting_current_tension": "", "resulting_closeness": "reconciled after the telescope",
            "evidence_source": "DIALOGUE_TURN", "evidence_detail": "Clip 9 dialogue",
            "evidence_dialogue_turn_order": 1,
        }])
        assert r9.status_code == 200, r9.text

        # Clip 10: world fact corrected.
        cand10 = uuid.uuid4()
        _seed_candidate(application, cand10, episode_id, clip_index=10)
        r10 = _approve(client, cand10, confirmed_memory_deltas=[{
            "kind": "WORLD_FACT_DELTA", "operation": "UPDATE", "target_stable_id": fact_target,
            "fact_summary": "The harbor tariffs were rolled back after the council meeting",
            "evidence_source": "APPROVED_ACTION", "evidence_detail": "notice board shown in the approved render",
        }])
        assert r10.status_code == 200, r10.text

        # Clip 11: thread resolved.
        cand11 = uuid.uuid4()
        _seed_candidate(application, cand11, episode_id, clip_index=11)
        r11 = _approve(client, cand11, confirmed_memory_deltas=[{
            "kind": "THREAD_DELTA", "operation": "UPDATE", "target_stable_id": thread_target,
            "current_state": "Luca finally explains why he left", "status": "RESOLVED",
            "evidence_source": "ACTUAL_ENDING", "evidence_detail": "explained on screen",
        }])
        assert r11.status_code == 200, r11.text

        # Clip 12: callback payoff.
        cand12 = uuid.uuid4()
        _seed_candidate(application, cand12, episode_id, clip_index=12)
        r12 = _approve(client, cand12, confirmed_memory_deltas=[{
            "kind": "CALLBACK_DELTA", "operation": "UPDATE", "target_stable_id": callback_target,
            "payoff_summary": "the old radio finally plays Marco's voice",
            "evidence_source": "ACTUAL_ENDING", "evidence_detail": "radio payoff shown on screen",
        }])
        assert r12.status_code == 200, r12.text

    # sec.23 final memory-state expectations: latest corrected epistemic
    # state only; latest current relationship snapshot; no-longer-active
    # promise/callback/thread absent from the active projection.
    final_payload = _next_planner_payload(application, episode_id)
    final_characters = final_payload["creative_authority"]["characters_relationships_world"]["characters"]
    final_relationships = final_payload["creative_authority"]["characters_relationships_world"]["relationships"]
    final_durable = final_payload["canonical_reality"]["durable_memory"]

    assert final_characters["Alberto"]["canonical_current_state"]["knowledge"] == [
        {"epistemic_status": "KNOWS_TRUE", "fact_summary": "Alberto now knows Marco is back in port"}
    ]
    assert "Alberto believes Marco is still at sea" not in str(final_payload)

    luca_alberto = next(
        item for item in final_relationships
        if {item["character_a"], item["character_b"]} == {"Luca", "Alberto"}
    )
    assert luca_alberto["canonical_current_state"].get("current_tension") is None
    assert luca_alberto["canonical_current_state"]["closeness"] == "reconciled after the telescope"

    assert final_durable["open_promises"] == []
    assert final_durable["open_callbacks"] == []
    assert final_durable["unresolved_threads"] == []
    world_fact_summaries = [item["fact_summary"] for item in final_durable["world_facts"]]
    assert world_fact_summaries == ["The harbor tariffs were rolled back after the council meeting"]
    assert "The harbor tariffs changed" not in str(final_payload)

    # sec.24: replay equivalence -- reconstructing StoryMemory purely from
    # the immutable StoryEvent history must equal the persisted projection.
    with application.state.session_factory() as session:
        snapshot = replay_story_projection(session, episode_id)
        episode = session.get(Episode, episode_id)
        persisted_memory_json = episode.story_projection.memory_json if episode.story_projection else {}
        assert snapshot.memory.model_dump(mode="json") == persisted_memory_json

        # sec.25: StoryLedger/StoryMemory consistency -- the full immutable
        # event history exists and is strictly ordered/hash-chained (the
        # real invariant verified elsewhere by verify_event_chain), and the
        # Planner-visible projection above is a strict subset/derivation of
        # it, never contradicting it -- resolved items remain in history.
        events = session.scalars(
            select(StoryEvent)
            .where(StoryEvent.episode_id == episode_id)
            .where(StoryEvent.event_type == StoryEventType.MEMORY_DELTA_CONFIRMED)
            .order_by(StoryEvent.sequence_number)
        ).all()
        assert len(events) == 12
        promise_kinds = [e.payload_json["delta"]["kind"] for e in events if e.payload_json["delta"]["kind"] == "PROMISE_DELTA"]
        assert promise_kinds == ["PROMISE_DELTA", "PROMISE_DELTA"]  # CREATE (Clip 3) + UPDATE (Clip 8), both retained
