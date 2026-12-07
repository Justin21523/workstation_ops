from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from h3_studio.api.routes import planning
from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Act,
    Candidate,
    Clip,
    Episode,
    Project,
    RenderJob,
    StoryStructureRevision,
)
from h3_studio.domain.enums import CandidateStatus, ClipStatus, RenderJobStatus
from h3_studio.integrations.comfyui.types import PromptSubmission
from h3_studio.integrations.llm.protocol import LLMGenerationResponse
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


async def _no_startup_recovery(_application: object) -> RecoverySummary:
    return RecoverySummary(
        scanned=0,
        reconciled=0,
        unresolved=0,
        interrupted=0,
        failed=0,
        items=(),
    )


def test_prompt_preview_endpoint_uses_deterministic_master(tmp_path: Path) -> None:
    settings = AppSettings(environment="test", project_root=tmp_path)
    payload = {
        "purpose": "advance",
        "story_intent": "They decide.",
        "style": "stylized",
        "continuity": "continue",
        "camera": "medium",
        "actions": "look",
        "audio": "quiet ambience",
        "ending_state": "decided",
        "bindings": [
            {
                "speaker_key": "S-A",
                "subject_index": 1,
                "character_label": "Nova",
                "picture_slot_indexes": [1],
                "audio_slot_index": 1,
            }
        ],
    }

    with TestClient(create_app(settings, startup_recovery=_no_startup_recovery)) as client:
        response = client.post("/api/v1/planning/preview", json=payload)

    assert response.status_code == 200
    body = response.json()
    assert body["prompt_master_version"] == "pm-v2"
    assert "Nova" in body["prompt"]


def test_planning_routes_are_registered(tmp_path: Path) -> None:
    settings = AppSettings(environment="test", project_root=tmp_path)
    application = create_app(settings, startup_recovery=_no_startup_recovery)

    paths = set(application.openapi()["paths"])

    assert "/api/v1/planning/plan" in paths
    assert "/api/v1/planning/preview" in paths
    assert "/api/v1/planning/review-clip-spec" in paths
    assert "/api/v1/planning/repair-clip-spec" in paths
    assert "/api/v1/planning/prepare-candidate" in paths
    assert "/api/v1/planning/llm/health" in paths
    assert "/api/v1/planning/candidates/{candidate_id}/submit" in paths
    assert "/api/v1/planning/episodes/{episode_id}/resume" in paths
    assert "/api/v1/planning/episodes/{episode_id}/plan-next" in paths
    assert "/api/v1/planning/episodes/{episode_id}/planning-context" in paths
    assert "/api/v1/planning/episodes/{episode_id}/propose-story-packet" in paths
    assert "/api/v1/planning/episodes/{episode_id}/auto-plan-next" in paths
    assert "/api/v1/planning/episodes/{episode_id}/auto-prepare-next" in paths
    assert "/api/v1/planning/episodes/{episode_id}/propose-acts" in paths
    assert "/api/v1/planning/episodes/{episode_id}/acts/{act_id}/propose-scenes" in paths
    assert "/api/v1/planning/episodes/{episode_id}/scenes/{scene_id}/propose-beats" in paths
    assert "/api/v1/planning/revisions/{revision_id}" in paths


def test_story_system_routes_are_registered(tmp_path: Path) -> None:
    settings = AppSettings(environment="test", project_root=tmp_path)
    application = create_app(settings, startup_recovery=_no_startup_recovery)

    paths = set(application.openapi()["paths"])

    assert "/api/v1/story/episodes/{episode_id}/bible" in paths
    assert "/api/v1/story/episodes/{episode_id}/memory" in paths
    assert "/api/v1/story/episodes/{episode_id}/memory/propose" in paths
    assert "/api/v1/story/episodes/{episode_id}/events" in paths
    assert "/api/v1/story/episodes/{episode_id}/projection/verify" in paths
    assert "/api/v1/story/episodes/{episode_id}/pacing" in paths


def test_auto_plan_next_chains_story_packet_and_clip_spec(
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    settings = AppSettings(environment="test", project_root=tmp_path)
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    episode_id = uuid.uuid4()

    class FakeProvider:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.responses = iter(
                [
                    {
                        "purpose": "advance",
                        "story_intent": "They decide.",
                        "style": "cinematic",
                        "continuity": "continue",
                        "camera": "medium",
                        "actions": "look",
                        "audio": "dialogue",
                        "ending_state": "decided",
                        "dialogue_turns": [{"order": 1, "speaker_key": "S-A", "text": "We decide."}],
                        "first_speaker": "S-A",
                        "last_speaker": "S-A",
                        "bindings": [
                            {
                                "speaker_key": "S-A",
                                "subject_index": 1,
                                "character_label": "Nova",
                                "picture_slot_indexes": [1],
                                "audio_slot_index": 1,
                            }
                        ],
                    },
                ]
            )

        async def __aenter__(self) -> FakeProvider:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def generate(self, _request: Any) -> LLMGenerationResponse:
            # LF2-R4T-F14-Q2P: promoted two-stage planning issues a small
            # Stage A mode-selector call before the full Stage B call this
            # fixture already queues -- detect it by its narrow schema and
            # answer with a plain mode choice, never consuming the queued
            # full-proposal response.
            schema_properties = set(((_request.json_schema or {}).get("properties") or {}).keys())
            if schema_properties and schema_properties <= {"dialogue_mode", "planning_reason_code"}:
                return LLMGenerationResponse(
                    content=json.dumps({"dialogue_mode": "ORDINARY_DIALOGUE"}), model="fake"
                )
            return LLMGenerationResponse(
                content=json.dumps(next(self.responses)),
                model="fake",
            )

    context = planning.EpisodePlanningContextResponse(
        episode_id=episode_id,
        episode_number=1,
        title="Episode",
        target_runtime_sec=600,
        bible={"premise": "A choice matters."},
        canonical_story_state={"location": "harbor"},
        next_clip_index=1,
        last_canonical_clip_id=None,
        last_canonical_candidate_id=None,
        actual_ending_state={"location": "harbor"},
        acts=[],
        story_packet_context={
            "episode_title": "Episode",
            "act_title": "Act",
            "scene_title": "Scene",
            "beat_title": "Beat",
            "goal": "goal",
            "conflict": "conflict",
            "required_change": "change",
            "valid_speakers": ["S-A"],
            "entry_state": {"location": "harbor"},
            "exit_state": {"location": "lookout"},
            "episode": {"title": "Episode", "visual_style": "cinematic", "story_memory": {}},
            "creative_director_context": {
                "directing": {
                    "visual_grammar": "cinematic",
                    "camera_grammar": "",
                    "editing_rhythm": "",
                },
                "audio": {"dialogue_priority": "", "ambience_philosophy": ""},
                "characters": {},
                "relationships": [],
                "world": {},
            },
            "story_memory": {},
            "episode_bible": {},
            "production_constraints": {"video_context": 22, "audio_context": 22},
            "workflow_role": "START",
        },
    )
    monkeypatch.setattr(planning, "LlamaCppProvider", FakeProvider)
    monkeypatch.setattr(planning, "episode_planning_context", lambda *_args: context)

    if hasattr(application.state, "runtime_service"):

        async def fake_switch(*_args: Any, **_kwargs: Any) -> None:
            pass

        monkeypatch.setattr(application.state.runtime_service, "switch", fake_switch)

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/planning/episodes/{episode_id}/auto-plan-next",
            json={"creative_direction": "Focus on the decision."},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["story_packet"]["entry_state"] == {"location": "harbor"}
    assert body["clip_spec"]["purpose"] == "advance"
    assert body["prompt_master_version"] == "pm-v2"


def test_episode_planning_context_returns_hierarchy_and_canonical_state(
    tmp_path: Path,
) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'context.db'}",
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    with application.state.session_factory() as session:
        project = Project(name="Context", slug="context")
        episode = Episode(
            project=project,
            episode_number=1,
            title="Context Episode",
            bible_json={"premise": "A decision changes the journey."},
            canonical_story_state_json={"location": "harbor"},
        )
        session.add(project)
        session.commit()
        episode_id = episode.id

    with TestClient(application) as client:
        response = client.get(f"/api/v1/planning/episodes/{episode_id}/planning-context")

    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Context Episode"
    assert body["bible"]["premise"].startswith("A decision")
    assert body["canonical_story_state"] == {"location": "harbor"}
    assert body["next_clip_index"] == 1
    assert body["acts"] == []


def test_planning_revision_lifecycle_is_idempotent_for_confirmation(tmp_path: Path) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'revisions.db'}",
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    with application.state.session_factory() as session:
        project = Project(name="Revision", slug="revision")
        episode = Episode(project=project, episode_number=1, title="Episode")
        session.add(project)
        session.commit()
        episode_id = episode.id

    with TestClient(application) as client:
        created = client.post(
            f"/api/v1/planning/episodes/{episode_id}/revisions",
            json={
                "revision_type": "STORY_PACKET",
                "payload": {"title": "The choice", "required_change": "A route is selected"},
                "source_model": "fake",
                "prompt_version": "planner-v1",
            },
        )
        assert created.status_code == 201
        revision_id = created.json()["id"]
        confirmed = client.post(f"/api/v1/planning/revisions/{revision_id}/confirm")
        confirmed_again = client.post(f"/api/v1/planning/revisions/{revision_id}/confirm")

    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "CONFIRMED"
    assert confirmed_again.status_code == 200
    assert confirmed_again.json()["status"] == "CONFIRMED"


def test_confirmed_act_revision_is_applied_to_hierarchy(tmp_path: Path) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'act-revision.db'}",
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    with application.state.session_factory() as session:
        project = Project(name="Act", slug="act")
        episode = Episode(project=project, episode_number=1, title="Episode")
        session.add(project)
        session.commit()
        episode_id = episode.id

    with TestClient(application) as client:
        created = client.post(
            f"/api/v1/planning/episodes/{episode_id}/revisions",
            json={
                "revision_type": "ACT_PLAN",
                "payload": {
                    "acts": [
                        {
                            "sequence_number": 1,
                            "title": "The departure",
                            "purpose": "Set the journey in motion",
                        }
                    ],
                },
            },
        )
        assert created.status_code == 201
        confirmed = client.post(f"/api/v1/planning/revisions/{created.json()['id']}/confirm")

    assert confirmed.status_code == 200
    with application.state.session_factory() as session:
        acts = session.query(Act).all()
        structure_revisions = session.query(StoryStructureRevision).all()
    assert len(acts) == 1
    assert acts[0].title == "The departure"
    assert len(structure_revisions) == 1
    assert structure_revisions[0].change_type == "ACT_PLAN_CONFIRMED"


def test_plan_next_uses_canonical_resume_state(
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    settings = AppSettings(environment="test", project_root=tmp_path)
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    episode_id = uuid.uuid4()
    canonical_clip_id = uuid.uuid4()
    canonical_candidate_id = uuid.uuid4()
    captured: list[str] = []

    class FakeProvider:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def __aenter__(self) -> FakeProvider:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def generate(self, request: Any) -> LLMGenerationResponse:
            captured.append(request.messages[-1].content)
            # LF2-R4T-F14-Q2P: answer the promoted two-stage planner's small
            # Stage A mode-selector call directly rather than letting it
            # fail schema validation against the full-proposal fixture below
            # (which would still succeed via the bounded single-stage
            # fallback, but obscures what this test is actually checking).
            schema_properties = set(((request.json_schema or {}).get("properties") or {}).keys())
            if schema_properties and schema_properties <= {"dialogue_mode", "planning_reason_code"}:
                return LLMGenerationResponse(
                    content=json.dumps({"dialogue_mode": "ORDINARY_DIALOGUE"}), model="fake"
                )
            return LLMGenerationResponse(
                content=json.dumps(
                    {
                        "purpose": "advance",
                        "story_intent": "They act on the decision.",
                        "style": "cinematic",
                        "continuity": "continue",
                        "camera": "medium",
                        "actions": "move",
                        "audio": "room tone",
                        "ending_state": "moved",
                        "dialogue_turns": [{"order": 1, "speaker_key": "S-A", "text": "We move."}],
                        "first_speaker": "S-A",
                        "last_speaker": "S-A",
                        "bindings": [
                            {
                                "speaker_key": "S-A",
                                "subject_index": 1,
                                "character_label": "Nova",
                                "picture_slot_indexes": [1],
                                "audio_slot_index": 1,
                            }
                        ],
                    }
                ),
                model="fake",
            )

    monkeypatch.setattr(planning, "LlamaCppProvider", FakeProvider)
    monkeypatch.setattr(
        planning,
        "resolve_episode_resume_point",
        lambda _session, _episode_id: type(
            "Point",
            (),
            {
                "episode_id": episode_id,
                "next_clip_index": 2,
                "resume_clip_id": uuid.uuid4(),
                "last_canonical_clip_id": canonical_clip_id,
                "last_canonical_candidate_id": canonical_candidate_id,
                "canonical_latent_path": "canonical/clip-1.latent",
                "actual_ending_state": {"location": "bridge", "emotion": "resolved"},
            },
        )(),
    )

    packet = {
        "episode_title": "Episode",
        "act_title": "Act",
        "scene_title": "Scene",
        "beat_title": "Beat",
        "goal": "goal",
        "conflict": "conflict",
        "required_change": "change",
        "valid_speakers": ["S-A"],
        "canonical_history": [{"clip_index": 1, "ending_state": "decided"}],
    }
    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/planning/episodes/{episode_id}/plan-next",
            json=packet,
        )

    assert response.status_code == 200
    # LF2-R4T-F14-Q2P: the promoted two-stage planner issues a small Stage A
    # request before the full Stage-B request that actually carries the
    # canonical resume state -- check across every captured request rather
    # than assuming position 0.
    assert any('"location": "bridge"' in content for content in captured)
    assert any(str(canonical_candidate_id) in content for content in captured)


class _FakeComfyClient:
    async def __aenter__(self) -> _FakeComfyClient:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def submit(self, _workflow: dict[str, Any], *, client_id: str) -> PromptSubmission:
        return PromptSubmission(prompt_id=f"prompt-for-{client_id}", queue_number=1)


def test_submit_planned_candidate_uses_persisted_workflow_snapshot(
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'submit.db'}",
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)

    with application.state.session_factory() as session:
        project = Project(name="Submit", slug="submit")
        episode = Episode(project=project, episode_number=1, title="Episode")
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.QUEUED,
            final_prompt="safe prompt",
            seed=42,
            workflow_snapshot_json={
                "api_prompt": {"1": {"class_type": "Prompt"}},
                "metadata": {"profile_key": "test"},
            },
        )
        RenderJob(
            candidate=candidate,
            attempt_number=1,
            status=RenderJobStatus.QUEUED,
            backend_key="comfyui.test",
        )
        session.add(project)
        session.commit()
        candidate_id = candidate.id

    async def fake_switch(*_args: Any, **_kwargs: Any) -> None:
        pass

    monkeypatch.setattr(application.state.runtime_service, "switch", fake_switch)

    with TestClient(application) as client:
        response = client.post(f"/api/v1/planning/candidates/{candidate_id}/submit")

    assert response.status_code == 202
    body = response.json()
    # Planning authorization only makes the job worker-eligible.  The worker,
    # and therefore ComfyUI submission, is a separate explicit operation.
    assert body["candidate_status"] == "QUEUED"
    assert body["render_job_status"] == "QUEUED"
    assert body["external_job_id"] is None


def test_prepare_candidate_blocks_on_preflight(tmp_path: Path) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'preflight_block.db'}",
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)

    with application.state.session_factory() as session:
        project = Project(name="Blocked Project", slug="blocked-project")
        episode = Episode(project=project, episode_number=1, title="Episode")
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PLANNED)
        session.add(project)
        session.commit()
        clip_id = clip.id

    with TestClient(application) as client:
        payload = {
            "clip_id": str(clip_id),
            "seed": 42,
            "output_prefix": "blocked",
            "latent_prefix": "blocked",
            "spec": {
                "purpose": "advance",
                "story_intent": "Intended.",
                "style": "style",
                "continuity": "continue",
                "camera": "medium",
                "actions": "none",
                "audio": "silence",
                "ending_state": "done",
                "bindings": [
                    {
                        "speaker_key": "S1",
                        "subject_index": 1,
                        "character_label": "Luca",
                        "picture_slot_indexes": [1],
                        "audio_slot_index": 1,
                    }
                ],
            },
        }
        response = client.post("/api/v1/planning/prepare-candidate", json=payload)

    assert response.status_code == 409
    assert "Candidate preparation is blocked by preflight checks" in response.json()["detail"]
