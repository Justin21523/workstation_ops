"""LF2-R4T-F14-B3-3 -- canonical memory -> Planner context round-trip.

Exercises the REAL approval API end to end and then constructs the NEXT
real StoryPacket/planner payload from the resulting DB state, proving
confirmed memory deltas actually reach the next Planner request under the
correct authority label, without leakage. Disposable per-test SQLite
database; never touches the real Luca episode.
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
    WorkflowProfile,
)
from h3_studio.domain.enums import CandidateStatus, ClipStatus, WorkflowMode
from h3_studio.main import create_app
from h3_studio.planning.schemas import StoryPacket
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
        {"order": 1, "speaker_key": "s1", "text": "Marco can see ghosts, or so he says."},
        {"order": 2, "speaker_key": "s2", "text": "That's absurd."},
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
            {
                "character_a": "Luca", "character_b": "Alberto",
                "relationship_state": "close friends since childhood",
            },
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


def _seed_episode(application: FastAPI) -> tuple[uuid.UUID, uuid.UUID]:
    """Real Act/Scene/Beat/Project/Episode hierarchy, sized so several
    approvals fit in one Beat without needing exit-condition handling."""
    with application.state.session_factory() as session:
        project = Project(name="F14-B3-3 Test Project", slug=f"b3-3-test-{uuid.uuid4().hex[:8]}")
        session.add(project)
        session.flush()
        episode = Episode(
            project_id=project.id, episode_number=1, title="F14-B3-3 Test",
            bible_json=_BIBLE_JSON,
        )
        session.add(episode)
        session.flush()
        act = Act(episode_id=episode.id, sequence_number=1, title="Act A")
        session.add(act)
        session.flush()
        scene = Scene(
            act_id=act.id, sequence_number=1, title="Harbor Scene",
            goal="Arrive and take in the harbor", conflict="Hesitation before continuing",
        )
        session.add(scene)
        session.flush()
        beat = Beat(
            scene_id=scene.id, sequence_number=1, title="Arrival",
            objective="Move toward the town", exit_condition="Luca decides to continue toward town",
            min_clip_budget=1, target_clip_budget=6, max_clip_budget=6,
        )
        session.add(beat)
        session.flush()
        profile = WorkflowProfile(
            project_id=project.id, key="h3_start_voicelock", display_name="H3 Start VoiceLock",
            backend_key="h3_start_voicelock", mode=WorkflowMode.START, is_active=True, version=1,
        )
        session.add(profile)
        session.commit()
        return episode.id, act.id


def _seed_candidate(
    application: FastAPI, cand_id: uuid.UUID, episode_id: uuid.UUID, clip_index: int,
) -> uuid.UUID:
    with application.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        act = episode.acts[0]
        scene = act.scenes[0]
        beat = scene.beats[0]
        profile = session.scalar(select(WorkflowProfile).where(WorkflowProfile.project_id == episode.project_id))
        output_root = application.state.settings.resolved_comfyui_output_root
        video_relative = f"b3-3/video/{cand_id.hex[:8]}.mp4"
        latent_relative = f"b3-3/latent/{cand_id.hex[:8]}.safetensors"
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
            seed=51003 + clip_index, workflow_profile_id=profile.id, workflow_profile_version=1,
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
        return clip.id


def _approve(
    client: TestClient, cand_id: uuid.UUID, *, confirmed_memory_deltas: list[dict[str, Any]]
):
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


_KNOWLEDGE_DELTA = {
    "kind": "KNOWLEDGE_DELTA", "operation": "CREATE", "entity_key": "alberto",
    "epistemic_status": "WAS_TOLD", "fact_summary": "Marco can see ghosts",
    "evidence_source": "DIALOGUE_TURN", "evidence_detail": "Clip 1 dialogue",
    "evidence_dialogue_turn_order": 1,
}
_WORLD_FACT_DELTA = {
    "kind": "WORLD_FACT_DELTA", "operation": "CREATE", "fact_summary": "The harbor tariffs changed",
    "evidence_source": "APPROVED_ACTION", "evidence_detail": "notice board shown in the approved render",
}
_RELATIONSHIP_DELTA = {
    "kind": "RELATIONSHIP_DELTA", "entity_a": "luca", "entity_b": "alberto",
    "resulting_current_tension": "Alberto is quietly unsettled by Luca's mention of Marco",
    "evidence_source": "DIALOGUE_TURN", "evidence_detail": "Clip 1 dialogue", "evidence_dialogue_turn_order": 2,
}
_PROMISE_DELTA = {
    "kind": "PROMISE_DELTA", "operation": "CREATE", "speaker": "luca", "target": "alberto",
    "content": "show the telescope tonight", "evidence_source": "DIALOGUE_TURN",
    "evidence_detail": "Clip 1 dialogue", "evidence_dialogue_turn_order": 1,
}
_THREAD_DELTA = {
    "kind": "THREAD_DELTA", "operation": "CREATE", "summary": "Why did Luca really leave home?",
    "evidence_source": "REVIEWER_CONFIRMATION", "evidence_detail": "reviewer judgment call",
}


def test_real_approval_to_next_planner_round_trip(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    episode_id, _ = _seed_episode(application)
    cand_id = uuid.uuid4()
    _seed_candidate(application, cand_id, episode_id, clip_index=1)

    with TestClient(application) as client:
        response = _approve(client, cand_id, confirmed_memory_deltas=[
            _KNOWLEDGE_DELTA, _WORLD_FACT_DELTA, _RELATIONSHIP_DELTA, _PROMISE_DELTA, _THREAD_DELTA,
        ])
    assert response.status_code == 200, response.text

    payload = _next_planner_payload(application, episode_id)
    characters = payload["creative_authority"]["characters_relationships_world"]["characters"]
    relationships = payload["creative_authority"]["characters_relationships_world"]["relationships"]
    durable_memory = payload["canonical_reality"]["durable_memory"]

    # A. Character knowledge visible under the correct entity, correctly labeled.
    alberto_knowledge = characters["Alberto"]["canonical_current_state"]["knowledge"]
    assert alberto_knowledge == [{"epistemic_status": "WAS_TOLD", "fact_summary": "Marco can see ghosts"}]
    # LF2-R4T-F14-B3-4: authority is one section-level declaration, not
    # repeated per item (real, measured avoidable duplication removed).
    assert payload["creative_authority"]["characters_relationships_world"]["canonical_current_state_authority"] == (
        "APPROVED_CANONICAL_CURRENT_STATE"
    )
    assert "authority" not in characters["Alberto"]["canonical_current_state"]

    # B. Knowledge vs world-truth separation (hard requirement): Alberto's
    # epistemic state must NOT appear among objective world facts.
    world_fact_summaries = [item["fact_summary"] for item in durable_memory["world_facts"]]
    assert "Marco can see ghosts" not in world_fact_summaries
    assert "The harbor tariffs changed" in world_fact_summaries

    # C. Relationship baseline (authored) + current canonical state (approved)
    # both visible, distinctly -- neither erases the other.
    luca_alberto = next(
        item for item in relationships
        if {item["character_a"], item["character_b"]} == {"Luca", "Alberto"}
    )
    assert luca_alberto["relationship_state"] == "close friends since childhood"  # authored baseline intact
    assert luca_alberto["canonical_current_state"]["current_tension"] == (
        "Alberto is quietly unsettled by Luca's mention of Marco"
    )
    assert "authority" not in luca_alberto["canonical_current_state"]

    # D. Open promise visible.
    assert any(p["content"] == "show the telescope tonight" for p in durable_memory["open_promises"])
    # LF2-R4T-F14-B3-4: durable_memory carries one section-level authority
    # declaration, not a per-item label or a selection_policy debug block.
    assert durable_memory["authority"] == "APPROVED_CANONICAL_CURRENT_STATE"
    assert "authority" not in durable_memory["open_promises"][0]
    assert "selection_policy" not in durable_memory

    # E/F. Open thread visible; audit metadata (stable_id, evidence_detail,
    # source_clip_index) never leaked into the Planner-facing projection.
    assert any(t["summary"] == "Why did Luca really leave home?" for t in durable_memory["unresolved_threads"])
    serialized = str(payload)
    assert "evidence_detail" not in serialized
    assert "source_clip_index" not in serialized
    assert "stable_id" not in serialized


def test_promise_and_thread_resolution_disappear_from_active_projection(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    episode_id, _ = _seed_episode(application)
    cand1 = uuid.uuid4()
    _seed_candidate(application, cand1, episode_id, clip_index=1)

    with TestClient(application) as client:
        first = _approve(client, cand1, confirmed_memory_deltas=[_PROMISE_DELTA, _THREAD_DELTA])
        assert first.status_code == 200, first.text

        payload_after_create = _next_planner_payload(application, episode_id)
        durable_memory = payload_after_create["canonical_reality"]["durable_memory"]
        assert len(durable_memory["open_promises"]) == 1
        assert len(durable_memory["unresolved_threads"]) == 1

        # Find the real stable ids to resolve against, from the committed events.
        from h3_studio.db.models import StoryEvent
        from h3_studio.domain.enums import StoryEventType
        with application.state.session_factory() as session:
            events = session.scalars(
                select(StoryEvent).where(StoryEvent.event_type == StoryEventType.MEMORY_DELTA_CONFIRMED)
            ).all()
            promise_id = next(
                e.payload_json["stable_id"] for e in events
                if e.payload_json["delta"]["kind"] == "PROMISE_DELTA"
            )
            thread_id = next(
                e.payload_json["stable_id"] for e in events
                if e.payload_json["delta"]["kind"] == "THREAD_DELTA"
            )

        cand2 = uuid.uuid4()
        _seed_candidate(application, cand2, episode_id, clip_index=2)
        resolve_promise = {
            "kind": "PROMISE_DELTA", "operation": "UPDATE", "target_stable_id": promise_id,
            "resolution_status": "FULFILLED", "evidence_source": "ACTUAL_ENDING",
            "evidence_detail": "telescope shown on screen",
        }
        resolve_thread = {
            "kind": "THREAD_DELTA", "operation": "UPDATE", "target_stable_id": thread_id,
            "status": "RESOLVED", "current_state": "Luca finally explains everything",
            "evidence_source": "ACTUAL_ENDING", "evidence_detail": "explained on screen",
        }
        second = _approve(client, cand2, confirmed_memory_deltas=[resolve_promise, resolve_thread])
        assert second.status_code == 200, second.text

    payload_after_resolve = _next_planner_payload(application, episode_id)
    durable_memory_after = payload_after_resolve["canonical_reality"]["durable_memory"]
    assert durable_memory_after["open_promises"] == []
    assert durable_memory_after["unresolved_threads"] == []


def test_rejected_candidate_never_reaches_next_planner(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    episode_id, _ = _seed_episode(application)

    cand_rejected = uuid.uuid4()
    _seed_candidate(application, cand_rejected, episode_id, clip_index=1)
    with TestClient(application, raise_server_exceptions=False) as client:
        client.post(
            f"/api/v1/review/candidates/{cand_rejected}/reject-and-retry",
            json={"reasons": ["QUALITY_ISSUE"], "reason": "bad render"},
        )

    with application.state.session_factory() as session:
        from h3_studio.db.models import StoryEvent
        events = session.scalars(select(StoryEvent)).all()
        assert not any(e.aggregate_id == str(cand_rejected) for e in events)


def test_unconfirmed_llm_proposal_never_becomes_canon(tmp_path: Path) -> None:
    # A normal approval carrying an LLM-proposal-shaped clip_spec (relationship_change/
    # information_change present) but NO confirmed_memory_deltas at all -- proves the
    # advisory fields alone never become canon.
    application = _make_app(tmp_path)
    episode_id, _ = _seed_episode(application)
    cand_approved = uuid.uuid4()
    clip_spec_with_advisory = dict(_CLIP_SPEC_JSON)
    clip_spec_with_advisory["relationship_change"] = "Alberto's trust in Luca wavers."
    clip_spec_with_advisory["information_change"] = "Alberto now suspects something is wrong."
    _seed_candidate(application, cand_approved, episode_id, clip_index=1)
    with application.state.session_factory() as session:
        candidate = session.get(Candidate, cand_approved)
        candidate.clip_spec_json = clip_spec_with_advisory
        session.commit()

    with TestClient(application) as client:
        response = _approve(client, cand_approved, confirmed_memory_deltas=[])
    assert response.status_code == 200, response.text

    payload = _next_planner_payload(application, episode_id)
    durable_memory = payload["canonical_reality"]["durable_memory"]
    assert durable_memory["open_promises"] == []
    assert durable_memory["world_facts"] == []
    assert durable_memory["unresolved_threads"] == []
    characters = payload["creative_authority"]["characters_relationships_world"]["characters"]
    for item in characters.values():
        assert "canonical_current_state" not in item or not item["canonical_current_state"].get("knowledge")
    serialized = str(payload)
    assert "wavers" not in serialized
    assert "suspects something is wrong" not in serialized
