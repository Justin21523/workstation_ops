from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from h3_studio.db.models import Act, Beat, Clip, Episode, Project, Scene
from h3_studio.domain.enums import ClipStatus, StoryActorType, StoryEventType
from h3_studio.production.candidate_approval import _probe_media_duration_seconds
from h3_studio.story.events import (
    append_story_event,
    replay_story_projection,
    verify_event_chain,
)
from h3_studio.story.pacing import evaluate_episode_pacing
from h3_studio.story.schemas import StoryEventPayload


def _episode(session: Session) -> Episode:
    project = Project(name="Story", slug=f"story-{uuid.uuid4().hex}")
    episode = Episode(project=project, episode_number=1, title="Pilot")
    session.add(project)
    session.flush()
    return episode


def test_story_events_are_idempotent_and_hash_chained(session: Session) -> None:
    episode = _episode(session)
    payload = StoryEventPayload(
        event_type=StoryEventType.BIBLE_UPDATED,
        aggregate_type="EPISODE",
        aggregate_id=str(episode.id),
        actor_type=StoryActorType.HUMAN,
        idempotency_key="bible-1",
        payload={
            "bible": {
                "title": "Pilot",
                "target_runtime_sec": 60,
                "premise": "A choice matters.",
                "theme": "Courage",
                "central_question": "Will they act?",
                "main_plot": {
                    "initial_goal": "Leave",
                    "main_obstacle": "Storm",
                    "stakes": "Safety",
                    "resolution": "They cooperate",
                },
                "opening_state": "At home",
                "ending_state": "On the road",
            }
        },
    )
    first = append_story_event(session, episode.id, payload)
    duplicate = append_story_event(session, episode.id, payload)
    second = append_story_event(
        session,
        episode.id,
        payload.model_copy(
            update={
                "event_type": StoryEventType.PACING_EVALUATED,
                "idempotency_key": "pacing-1",
                "payload": {
                    "report": {
                        "status": "PASS",
                        "recommended_action": "Continue.",
                    }
                },
            }
        ),
    )
    session.flush()

    assert first.id == duplicate.id
    assert second.sequence_number == 2
    assert verify_event_chain(session, episode.id).valid


def test_story_projection_replays_bible_and_pacing(session: Session) -> None:
    episode = _episode(session)
    bible_payload = {
        "title": "Pilot",
        "target_runtime_sec": 60,
        "premise": "A choice matters.",
        "theme": "Courage",
        "central_question": "Will they act?",
        "main_plot": {
            "initial_goal": "Leave",
            "main_obstacle": "Storm",
            "stakes": "Safety",
            "resolution": "They cooperate",
        },
        "opening_state": "At home",
        "ending_state": "On the road",
    }
    append_story_event(
        session,
        episode.id,
        StoryEventPayload(
            event_type=StoryEventType.BIBLE_UPDATED,
            aggregate_type="EPISODE",
            aggregate_id=str(episode.id),
            actor_type=StoryActorType.HUMAN,
            payload={"bible": bible_payload},
        ),
    )
    report = evaluate_episode_pacing(session, episode.id)
    append_story_event(
        session,
        episode.id,
        StoryEventPayload(
            event_type=StoryEventType.PACING_EVALUATED,
            aggregate_type="EPISODE",
            aggregate_id=str(episode.id),
            actor_type=StoryActorType.SYSTEM,
            payload={"report": report.model_dump(mode="json")},
        ),
    )
    snapshot = replay_story_projection(session, episode.id)

    assert snapshot.last_event_sequence == 2
    assert snapshot.bible is not None
    assert snapshot.bible.title == "Pilot"
    assert snapshot.pacing is not None
    assert snapshot.pacing.status == "PASS"


def test_pacing_blocks_five_identical_accepted_endings(session: Session) -> None:
    project = Project(name="Pacing", slug=f"pacing-{uuid.uuid4().hex}")
    episode = Episode(project=project, episode_number=1, title="Pilot")
    act = Act(episode=episode, sequence_number=1, title="Act")
    scene = Scene(act=act, sequence_number=1, title="Scene")
    beat = Beat(
        scene=scene,
        sequence_number=1,
        title="Beat",
        min_clip_budget=1,
        target_clip_budget=3,
        max_clip_budget=7,
    )
    session.add(project)
    session.flush()
    for index in range(1, 6):
        session.add(
            Clip(
                episode=episode,
                act=act,
                scene=scene,
                beat=beat,
                clip_index=index,
                status=ClipStatus.ACCEPTED,
                actual_ending_state_json={"location": "room"},
            )
        )
    session.flush()

    report = evaluate_episode_pacing(session, episode.id)

    assert report.status == "BLOCKED"
    assert "MICRO_ACTION_REPETITION" in report.codes


def test_media_duration_probe_is_safe_and_deterministic(monkeypatch) -> None:
    class Result:
        stdout = "7.25\n"

    monkeypatch.setattr(
        "h3_studio.production.candidate_approval.subprocess.run",
        lambda *args, **kwargs: Result(),
    )
    assert _probe_media_duration_seconds(Path("clip.mp4")) == 7.25

    def fail(*args, **kwargs):
        raise FileNotFoundError("ffprobe")

    monkeypatch.setattr(
        "h3_studio.production.candidate_approval.subprocess.run",
        fail,
    )
    assert _probe_media_duration_seconds(Path("clip.mp4")) is None


def test_story_packet_serialization_contains_no_runtime_authority(session: Session) -> None:
    from h3_studio.db.models import StoryProjection
    from h3_studio.story.packet import build_story_packet_context

    project = Project(
        name="Packet Test",
        slug="packet-test",
        settings_json={
            "narrative_style": "Dramatic",
            "tone_guidance": "Dark",
            "dialogue_guidance": "Minimalist",
            "camera_guidance": "Wide",
            "audio_guidance": "Windy",
            "global_creative_notes": "None",
        },
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Pilot",
        target_runtime_sec=300,
        bible_json={
            "premise": "Test premise",
            "character_arcs": "[]",
            "important_props": "[]",
            "planned_callbacks": "[]",
        },
    )
    act = Act(
        episode=episode,
        sequence_number=1,
        title="Act I",
        dramatic_function="Setup characters",
        notes="An important act notes",
    )
    scene = Scene(
        act=act,
        sequence_number=1,
        title="Scene I",
        location="Forest",
        participants_json=["Luca", "Elena"],
        notes="Quiet scene notes",
    )
    beat = Beat(
        scene=scene,
        sequence_number=1,
        title="Beat I",
        objective="Meet elena",
        character_change="Luca gets suspicious",
        notes="Suspicious beat notes",
    )

    projection = StoryProjection(
        episode=episode,
        memory_json={
            "established_facts": [{"fact": "Luca is here"}],
            "unresolved_threads": [],
            "character_knowledge": {},
            "relationship_state": {},
            "callbacks": [],
            "important_props": [],
            "promises": [],
            "locations_visited": ["Forest"],
        },
    )

    session.add(project)
    session.add(act)
    session.add(scene)
    session.add(beat)
    session.add(projection)
    session.flush()

    packet = build_story_packet_context(episode, runtime_first_enabled=True)

    # 1. 斷言所有新增的大綱設定屬性被正確序列化
    assert packet["current_act"]["dramatic_function"] == "Setup characters"
    assert packet["current_act"]["notes"] == "An important act notes"
    assert packet["current_scene"]["participants"] == ["Luca", "Elena"]
    assert packet["current_scene"]["notes"] == "Quiet scene notes"
    assert packet["current_beat"]["objective"] == "Meet elena"
    assert packet["current_beat"]["character_change"] == "Luca gets suspicious"
    assert packet["current_beat"]["notes"] == "Suspicious beat notes"

    # 2. 斷言 Story Memory 八大分類存在
    memory = packet["episode"]["story_memory"]
    assert "established_facts" in memory
    assert "locations_visited" in memory

    # 3. 嚴格斷言不含任何 runtime 敏感權威資料
    forbidden_keys = {
        "latent_path",
        "workflow_snapshot_json",
        "workflow_json",
        "node_ids",
        "model_paths",
        "shell_commands",
        "output_paths",
    }

    def scan_for_forbidden(data: Any):
        if isinstance(data, dict):
            for k, v in data.items():
                assert k not in forbidden_keys, f"Forbidden key '{k}' found in StoryPacket!"
                scan_for_forbidden(v)
        elif isinstance(data, (list, tuple)):
            for item in data:
                scan_for_forbidden(item)

    scan_for_forbidden(packet)
    print("Serialized StoryPacket payload passes authority audit successfully.")
