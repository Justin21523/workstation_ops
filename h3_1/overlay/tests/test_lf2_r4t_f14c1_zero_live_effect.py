"""LF2-R4T-F14-C1 -- the central zero-live-effect acceptance test.

Runs the real application planning path (approve-and-continue ->
auto_prepare_next_candidate) on a disposable Episode, once with shadow
runtime pacing enabled and once disabled, and asserts the LIVE scheduling
result and the next real Planner/LLM request payload are identical either
way. Uses environment="test" and a FakeProvider (matching the established
B3 pattern) so no real llama-server is ever contacted.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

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
        {"order": 1, "speaker_key": "s1", "text": "We should talk about tonight."},
        {"order": 2, "speaker_key": "s2", "text": "Alright."},
    ],
}
_BIBLE_JSON = {
    "creative_director_context": {
        "schema_version": "1.0",
        "characters": {"Luca": {"core_desire": "belong again"}, "Alberto": {"core_desire": "protect his crew"}},
        "relationships": [
            {"character_a": "Luca", "character_b": "Alberto", "relationship_state": "close friends since childhood"},
        ],
    },
}


async def _no_startup_recovery(*args, **kwargs):
    return None


_FIXED_IDS = {
    "project": uuid.UUID("11111111-1111-1111-1111-111111111111"),
    "episode": uuid.UUID("22222222-2222-2222-2222-222222222222"),
    "act": uuid.UUID("33333333-3333-3333-3333-333333333333"),
    "scene": uuid.UUID("44444444-4444-4444-4444-444444444444"),
    "beat": uuid.UUID("55555555-5555-5555-5555-555555555555"),
    "profile": uuid.UUID("66666666-6666-6666-6666-666666666666"),
    "candidate": uuid.UUID("77777777-7777-7777-7777-777777777777"),
    "clip": uuid.UUID("88888888-8888-8888-8888-888888888888"),
}


def _make_app(tmp_path: Path, *, shadow_enabled: bool) -> FastAPI:
    database_path = tmp_path / "studio.db"
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{database_path}",
        comfyui_output_root=(tmp_path / "comfyui-output"),
        shadow_runtime_pacing_enabled=shadow_enabled,
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    return application


def _seed_episode(application: FastAPI, *, fixed_ids: dict[str, uuid.UUID]) -> uuid.UUID:
    """Uses caller-supplied fixed UUIDs (not uuid4()) so two independent
    runs -- one with shadow pacing enabled, one disabled -- produce
    byte-identical Planner payloads: the only intended variable is the
    shadow flag itself, never incidental per-run random IDs."""
    with application.state.session_factory() as session:
        project = Project(id=fixed_ids["project"], name="F14-C1 Test Project", slug="c1-test-fixed")
        session.add(project)
        session.flush()
        episode = Episode(
            id=fixed_ids["episode"], project_id=project.id, episode_number=1,
            title="F14-C1 Test", bible_json=_BIBLE_JSON,
        )
        session.add(episode)
        session.flush()
        act = Act(id=fixed_ids["act"], episode_id=episode.id, sequence_number=1, title="Act A")
        session.add(act)
        session.flush()
        scene = Scene(
            id=fixed_ids["scene"], act_id=act.id, sequence_number=1,
            title="Harbor Scene", goal="Arrive", conflict="Hesitation",
        )
        session.add(scene)
        session.flush()
        beat = Beat(
            id=fixed_ids["beat"], scene_id=scene.id, sequence_number=1, title="Arrival",
            objective="Move toward town", exit_condition="Luca decides to continue toward town",
            min_clip_budget=1, target_clip_budget=6, max_clip_budget=6,
        )
        session.add(beat)
        session.flush()
        profile = WorkflowProfile(
            id=fixed_ids["profile"], project_id=project.id, key="h3_start_voicelock",
            display_name="H3 Start VoiceLock", backend_key="h3_start_voicelock",
            mode=WorkflowMode.START, is_active=True, version=1,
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
        from sqlalchemy import select
        profile = session.scalar(select(WorkflowProfile).where(WorkflowProfile.project_id == episode.project_id))
        output_root = application.state.settings.resolved_comfyui_output_root
        video_relative = f"c1/video/{cand_id.hex[:8]}.mp4"
        latent_relative = f"c1/latent/{cand_id.hex[:8]}.safetensors"
        (output_root / video_relative).parent.mkdir(parents=True, exist_ok=True)
        (output_root / latent_relative).parent.mkdir(parents=True, exist_ok=True)
        (output_root / video_relative).write_bytes(b"video-bytes")
        (output_root / latent_relative).write_bytes(b"latent-bytes")
        previous_canonical_clip_id = episode.last_canonical_clip_id if clip_index > 1 else None
        clip = Clip(
            id=_FIXED_IDS["clip"], episode_id=episode.id, act_id=act.id, scene_id=scene.id, beat_id=beat.id,
            clip_index=clip_index, status=ClipStatus.REVIEW_PENDING, purpose="develop",
            previous_canonical_clip_id=previous_canonical_clip_id,
        )
        session.add(clip)
        session.flush()
        candidate = Candidate(
            id=cand_id, clip_id=clip.id, candidate_number=1, status=CandidateStatus.REVIEW_PENDING,
            seed=71000 + clip_index, workflow_profile_id=profile.id, workflow_profile_version=1,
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


def _approve(client: TestClient, cand_id: uuid.UUID) -> dict[str, Any]:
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
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _next_planner_payload(application: FastAPI, episode_id: uuid.UUID) -> dict[str, Any]:
    with application.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        context = build_story_packet_context(episode, runtime_first_enabled=True)
        packet = StoryPacket.model_validate(context)
        return build_planner_input_payload(packet, creative_direction="")


def _normalize_wall_clock_timestamps(value: Any) -> Any:
    """The two runs approve at genuinely different wall-clock instants
    (confirmed_at is stamped from real time.now() at approval), which is
    expected and has nothing to do with shadow pacing. Normalize any ISO
    timestamp string (and the packet-wide manifest hash derived from it)
    so the comparison isolates exactly what this test exists to prove."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key in {"confirmed_at", "full_packet_manifest_hash"}:
                out[key] = "<normalized>"
            else:
                out[key] = _normalize_wall_clock_timestamps(item)
        return out
    if isinstance(value, list):
        return [_normalize_wall_clock_timestamps(item) for item in value]
    return value


def _run_one_approval(tmp_path: Path, *, shadow_enabled: bool) -> tuple[dict[str, Any], dict[str, Any]]:
    application = _make_app(tmp_path, shadow_enabled=shadow_enabled)
    episode_id = _seed_episode(application, fixed_ids=_FIXED_IDS)
    cand_id = _FIXED_IDS["candidate"]
    _seed_candidate(application, cand_id, episode_id, clip_index=1)
    with TestClient(application) as client:
        approve_response = _approve(client, cand_id)
    next_payload = _next_planner_payload(application, episode_id)
    return approve_response, next_payload


def test_planner_payload_identical_with_shadow_enabled_or_disabled(tmp_path: Path) -> None:
    enabled_dir = tmp_path / "enabled"
    disabled_dir = tmp_path / "disabled"
    enabled_dir.mkdir()
    disabled_dir.mkdir()

    approve_enabled, payload_enabled = _run_one_approval(enabled_dir, shadow_enabled=True)
    approve_disabled, payload_disabled = _run_one_approval(disabled_dir, shadow_enabled=False)

    # LIVE scheduling result: compare the semantically meaningful fields
    # (candidate_id/auto_run_id/auto_candidate_id are fresh per-run UUIDs
    # by construction and are excluded deliberately, not because they
    # differ due to shadow evaluation).
    for key in ("auto_next_status", "candidate_status", "clip_status"):
        assert approve_enabled[key] == approve_disabled[key], key

    # The real next Planner/LLM request payload must be byte/semantically
    # identical -- shadow evaluation must never leak into it. The only
    # normalized fields are wall-clock approval timestamps (and the hash
    # derived from them), which legitimately differ between two real,
    # separately-timed approval calls regardless of the shadow flag.
    assert _normalize_wall_clock_timestamps(payload_enabled) == _normalize_wall_clock_timestamps(
        payload_disabled
    )


def test_shadow_evaluation_only_logs_when_enabled(tmp_path: Path, monkeypatch) -> None:
    """Uses a direct monkeypatch on the module's logger.info rather than
    pytest's caplog: caplog's outcome depends on ambient logging
    configuration (level/propagation/handlers) that other tests in a full
    suite run may have already touched, which made this assertion flaky
    outside isolation. Patching the call site directly is immune to that."""
    import h3_studio.api.routes.planning as planning_module

    enabled_dir = tmp_path / "enabled"
    disabled_dir = tmp_path / "disabled"
    enabled_dir.mkdir()
    disabled_dir.mkdir()

    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        planning_module.logger, "info", lambda *args, **kwargs: calls.append(args)
    )

    _run_one_approval(enabled_dir, shadow_enabled=True)
    assert any(args and args[0] == "shadow_runtime_authority_evaluated" for args in calls)

    calls.clear()
    _run_one_approval(disabled_dir, shadow_enabled=False)
    assert not any(args and args[0] == "shadow_runtime_authority_evaluated" for args in calls)
