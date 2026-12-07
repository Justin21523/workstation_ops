from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import ClipStatus
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


@pytest.fixture
def app(settings):
    async def no_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(0, 0, 0, 0, 0, ())

    return create_app(settings, startup_recovery=no_recovery)


@pytest.fixture
def episode(session) -> Episode:
    project = Project(name="Generic production", slug="generic-production", settings_json={})
    value = Episode(
        project=project,
        episode_number=1,
        title="Authoring test",
        target_runtime_sec=660,
    )
    session.add(value)
    session.commit()
    session.refresh(value)
    return value


def meta(revision: int, key: str) -> dict[str, object]:
    return {"expected_revision": revision, "idempotency_key": key}


def test_story_crud_reorder_move_and_revision_history(app, episode) -> None:
    with TestClient(app) as client:
        first = client.post(
            f"/api/v1/story/episodes/{episode.id}/acts",
            json={**meta(0, "act-one"), "title": "Act One", "target_runtime_sec": 300},
        )
        assert first.status_code == 200, first.text
        act_one = first.json()["acts"][0]
        second = client.post(
            f"/api/v1/story/episodes/{episode.id}/acts",
            json={**meta(1, "act-two"), "title": "Act Two"},
        )
        assert second.status_code == 200, second.text
        act_two = second.json()["acts"][1]

        reordered = client.post(
            f"/api/v1/story/episodes/{episode.id}/acts/reorder",
            json={
                **meta(2, "reorder-acts"),
                "ordered_ids": [act_two["id"], act_one["id"]],
            },
        )
        assert reordered.status_code == 200, reordered.text
        assert [item["title"] for item in reordered.json()["acts"]] == ["Act Two", "Act One"]

        scene = client.post(
            f"/api/v1/story/acts/{act_one['id']}/scenes",
            json={**meta(3, "scene-one"), "title": "Scene One", "location": "Harbor"},
        )
        assert scene.status_code == 200, scene.text
        scene_id = next(item for act in scene.json()["acts"] for item in act["scenes"])["id"]
        moved = client.patch(
            f"/api/v1/story/scenes/{scene_id}",
            json={**meta(4, "move-scene"), "target_act_id": act_two["id"]},
        )
        assert moved.status_code == 200, moved.text
        assert moved.json()["acts"][0]["scenes"][0]["id"] == scene_id

        beat = client.post(
            f"/api/v1/story/scenes/{scene_id}/beats",
            json={**meta(5, "beat-one"), "title": "Decision", "target_clip_budget": 4},
        )
        assert beat.status_code == 200, beat.text
        beat_id = beat.json()["acts"][0]["scenes"][0]["beats"][0]["id"]
        duplicate = client.post(
            f"/api/v1/story/beats/{beat_id}/duplicate", json=meta(6, "duplicate-beat")
        )
        assert duplicate.status_code == 200, duplicate.text
        assert len(duplicate.json()["acts"][0]["scenes"][0]["beats"]) == 2

        stale = client.patch(
            f"/api/v1/story/beats/{beat_id}",
            json={**meta(6, "stale-beat"), "title": "Stale"},
        )
        assert stale.status_code == 409
        revisions = client.get(f"/api/v1/story/episodes/{episode.id}/structure-revisions").json()
        assert [item["revision_number"] for item in revisions] == list(range(7, 0, -1))
        assert all(item["actor"] == "desktop-operator" for item in revisions)


def test_delete_impact_and_archive_preserve_candidate(app, episode, session) -> None:
    with TestClient(app) as client:
        act = client.post(
            f"/api/v1/story/episodes/{episode.id}/acts",
            json={**meta(0, "delete-act"), "title": "Act"},
        ).json()["acts"][0]
        scene_response = client.post(
            f"/api/v1/story/acts/{act['id']}/scenes",
            json={**meta(1, "delete-scene"), "title": "Scene"},
        ).json()
        scene = scene_response["acts"][0]["scenes"][0]
        beat_response = client.post(
            f"/api/v1/story/scenes/{scene['id']}/beats",
            json={**meta(2, "delete-beat"), "title": "Beat"},
        ).json()
        beat = beat_response["acts"][0]["scenes"][0]["beats"][0]

        clip = Clip(
            episode_id=episode.id,
            act_id=uuid.UUID(act["id"]),
            scene_id=uuid.UUID(scene["id"]),
            beat_id=uuid.UUID(beat["id"]),
            clip_index=1,
            status=ClipStatus.PLANNED,
        )
        session.add(clip)
        session.commit()
        impact = client.get(f"/api/v1/story/structure/BEAT/{beat['id']}/delete-impact").json()
        assert impact["policy"] == "CONFIRM_REQUIRED"
        deleted = client.post(
            f"/api/v1/story/structure/BEAT/{beat['id']}/delete",
            json={
                **meta(3, "confirmed-delete"),
                "impact_fingerprint": impact["impact_fingerprint"],
            },
        )
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["acts"][0]["scenes"][0]["beats"] == []

        next_beat = client.post(
            f"/api/v1/story/scenes/{scene['id']}/beats",
            json={**meta(4, "protected-beat"), "title": "Protected"},
        ).json()["acts"][0]["scenes"][0]["beats"][0]
        protected_clip = Clip(
            episode_id=episode.id,
            act_id=uuid.UUID(act["id"]),
            scene_id=uuid.UUID(scene["id"]),
            beat_id=uuid.UUID(next_beat["id"]),
            clip_index=2,
            status=ClipStatus.PROMPT_READY,
        )
        protected_clip.candidates.append(Candidate(candidate_number=1))
        session.add(protected_clip)
        session.commit()
        impact = client.get(f"/api/v1/story/structure/BEAT/{next_beat['id']}/delete-impact").json()
        assert impact["policy"] == "ARCHIVE_ONLY"
        refused = client.post(
            f"/api/v1/story/structure/BEAT/{next_beat['id']}/delete",
            json={
                **meta(5, "refused-delete"),
                "impact_fingerprint": impact["impact_fingerprint"],
            },
        )
        assert refused.status_code == 422
        archived = client.post(
            f"/api/v1/story/structure/BEAT/{next_beat['id']}/archive",
            json={
                **meta(5, "archive-protected"),
                "impact_fingerprint": impact["impact_fingerprint"],
            },
        )
        assert archived.status_code == 200, archived.text
        assert client.get(
            f"/api/v1/story/episodes/{episode.id}/structure?include_archived=true"
        ).json()["acts"][0]["scenes"][0]["beats"][0]["archived_at"]
        assert session.get(Candidate, protected_clip.candidates[0].id) is not None


def test_story_structure_text_fields_round_trip_without_artificial_limits(app, episode) -> None:
    long_text = ("narrative " * 79) + "narrative"
    with TestClient(app) as client:
        act_response = client.post(
            f"/api/v1/story/episodes/{episode.id}/acts",
            json={**meta(0, "long-act"), "title": long_text, "notes": long_text},
        )
        assert act_response.status_code == 200, act_response.text
        act = act_response.json()["acts"][0]
        assert act["title"] == long_text
        assert act["notes"] == long_text

        scene_response = client.post(
            f"/api/v1/story/acts/{act['id']}/scenes",
            json={
                **meta(1, "long-scene"),
                "title": long_text,
                "location": long_text,
                "camera_profile": long_text,
                "entry_transition": long_text,
                "exit_transition": long_text,
                "notes": long_text,
            },
        )
        assert scene_response.status_code == 200, scene_response.text
        scene = scene_response.json()["acts"][0]["scenes"][0]
        assert scene["camera_profile"] == long_text
        assert scene["entry_transition"] == long_text
        assert scene["notes"] == long_text

        beat_response = client.post(
            f"/api/v1/story/scenes/{scene['id']}/beats",
            json={**meta(2, "long-beat"), "title": long_text, "notes": long_text},
        )
        assert beat_response.status_code == 200, beat_response.text
        beat = beat_response.json()["acts"][0]["scenes"][0]["beats"][0]
        assert beat["title"] == long_text
        assert beat["notes"] == long_text

        update_response = client.patch(
            f"/api/v1/story/acts/{act['id']}",
            json={**meta(3, "update-act-notes"), "notes": "Updated Act notes"},
        )
        assert update_response.status_code == 200, update_response.text
        assert update_response.json()["acts"][0]["notes"] == "Updated Act notes"
        assert (
            client.get(f"/api/v1/story/episodes/{episode.id}/structure").json()["acts"][0]["notes"]
            == "Updated Act notes"
        )


def test_story_memory_manual_proposal_round_trips_all_editable_categories(app, episode) -> None:
    memory = {
        "established_facts": [{"fact": "The lantern is lit"}],
        "unresolved_threads": [
            {
                "thread_id": "lantern",
                "summary": "Who lit the lantern?",
                "status": "OPEN",
                "introduced_clip_index": 1,
                "priority": "HIGH",
                "current_state": "Unknown",
            }
        ],
        "character_knowledge": {"Luca": ["The lantern is old"]},
        "relationship_state": {"Luca::Alberto": {"state": "Trusting", "notes": "Test"}},
        "callbacks": [{"setup": "A lantern appears", "payoff": "It guides them"}],
        "important_props": {"lantern": {"state": "lit", "location_or_owner": "Luca"}},
        "promises_and_commitments": [{"who": "Luca", "commitment": "Return", "status": "OPEN"}],
        "locations_visited": ["Rooftop"],
    }
    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/story/episodes/{episode.id}/memory/propose",
            json={"creative_direction": "manual correction", "custom_memory": memory},
        )
        assert response.status_code == 202, response.text
        actual = response.json()["memory"]
        assert actual["established_facts"] == memory["established_facts"]
        assert actual["unresolved_threads"][0]["thread_id"] == "lantern"
        assert actual["character_knowledge"] == memory["character_knowledge"]
        assert actual["relationship_state"] == memory["relationship_state"]
        assert actual["callbacks"] == memory["callbacks"]
        assert actual["important_props"] == memory["important_props"]
        assert actual["promises_and_commitments"] == memory["promises_and_commitments"]
        assert actual["locations_visited"] == memory["locations_visited"]


def test_structured_bible_draft_is_saveable_but_strictly_gates_planning(app, episode) -> None:
    with TestClient(app) as client:
        initial = client.get(f"/api/v1/story/episodes/{episode.id}/bible/draft")
        assert initial.status_code == 200
        assert initial.json()["bible"]["target_runtime_sec"] == 660
        assert initial.json()["validation"]["ready_for_planning"] is False

        bible = initial.json()["bible"]
        bible.update(
            {
                "title": "Complete Bible",
                "premise": "Two friends protect their home.",
                "theme": "Trust",
                "central_question": "Can trust survive pressure?",
                "main_plot": {
                    "initial_goal": "Protect the harbor",
                    "main_obstacle": "A rising storm",
                    "stakes": "Their community",
                    "resolution": "They cooperate",
                },
                "opening_state": "The harbor is calm.",
                "ending_state": "The harbor is safe.",
            }
        )
        saved = client.put(
            f"/api/v1/story/episodes/{episode.id}/bible/draft",
            json={**meta(0, "save-bible"), "bible": bible},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["validation"] == {"ready_for_planning": True, "errors": []}
        assert saved.json()["revision"] == 1


def test_story_bible_draft_rejects_unknown_fields(app, episode) -> None:
    with TestClient(app) as client:
        bible = client.get(f"/api/v1/story/episodes/{episode.id}/bible/draft").json()["bible"]
        bible["not_a_story_field"] = "must not be silently discarded"
        response = client.put(
            f"/api/v1/story/episodes/{episode.id}/bible/draft",
            json={**meta(0, "unknown-bible-field"), "bible": bible},
        )
        assert response.status_code == 422


def test_bible_then_continuous_story_mutations_use_latest_revision(app, episode) -> None:
    with TestClient(app) as client:
        bible = client.get(f"/api/v1/story/episodes/{episode.id}/bible/draft").json()["bible"]
        saved = client.put(
            f"/api/v1/story/episodes/{episode.id}/bible/draft",
            json={**meta(0, "chain-bible"), "bible": bible},
        )
        assert saved.status_code == 200
        revision = saved.json()["revision"]
        created = client.post(
            f"/api/v1/story/episodes/{episode.id}/acts",
            json={**meta(revision, "chain-act"), "title": "Act One"},
        )
        assert created.status_code == 200
        revision = created.json()["revision"]
        act_id = created.json()["acts"][0]["id"]
        edited = client.patch(
            f"/api/v1/story/acts/{act_id}",
            json={**meta(revision, "chain-edit"), "title": "Act One Edited"},
        )
        assert edited.status_code == 200
        revision = edited.json()["revision"]
        scene = client.post(
            f"/api/v1/story/acts/{act_id}/scenes",
            json={**meta(revision, "chain-scene"), "title": "Scene One"},
        )
        assert scene.status_code == 200
        assert scene.json()["revision"] == revision + 1
