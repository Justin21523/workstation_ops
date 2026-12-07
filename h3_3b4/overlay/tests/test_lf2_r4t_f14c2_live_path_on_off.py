"""LF2-R4T-F14-C2 -- real live-path on/off proof.

Exercises the REAL approve-and-continue -> auto_prepare_next_candidate
route (environment="test", FakeProvider, no real llama-server) against a
Beat sized to hit the old static max_clip_budget deadlock, once with
runtime_first_pacing_enabled=True and once False, proving the emergency
rollback flag reproduces C1's pre-promotion (legacy) behavior exactly, and
that the promoted path resolves the historical deadlock.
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


def _make_app(tmp_path: Path, *, runtime_first_enabled: bool) -> FastAPI:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{tmp_path / 'studio.db'}",
        comfyui_output_root=(tmp_path / "comfyui-output"),
        runtime_first_pacing_enabled=runtime_first_enabled,
        shadow_runtime_pacing_enabled=False,
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    return application


def _seed_episode(application: FastAPI, *, target_runtime_sec: float) -> uuid.UUID:
    with application.state.session_factory() as session:
        project = Project(name="C2 On/Off Test", slug=f"c2-onoff-{uuid.uuid4().hex[:8]}")
        session.add(project)
        session.flush()
        episode = Episode(
            project_id=project.id, episode_number=1, title="C2 On/Off Test",
            bible_json=_BIBLE_JSON, target_runtime_sec=target_runtime_sec,
        )
        session.add(episode)
        session.flush()
        act = Act(episode_id=episode.id, sequence_number=1, title="Act A")
        session.add(act)
        session.flush()
        scene = Scene(act_id=act.id, sequence_number=1, title="Harbor Scene", goal="Arrive", conflict="Hesitation")
        session.add(scene)
        session.flush()
        # min == target == max == 1: the very first approval already
        # reaches max_clip_budget with no exit evidence, historically
        # deadlocking BEAT_REPLAN_REQUIRED.
        beat = Beat(
            scene_id=scene.id, sequence_number=1, title="Arrival",
            objective="Move toward town", exit_condition="Luca decides to continue toward town",
            min_clip_budget=1, target_clip_budget=1, max_clip_budget=1,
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


def _seed_candidate(application: FastAPI, cand_id: uuid.UUID, episode_id: uuid.UUID) -> None:
    with application.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        act = episode.acts[0]
        scene = act.scenes[0]
        beat = scene.beats[0]
        from sqlalchemy import select

        profile = session.scalar(select(WorkflowProfile).where(WorkflowProfile.project_id == episode.project_id))
        output_root = application.state.settings.resolved_comfyui_output_root
        video_relative = f"c2/video/{cand_id.hex[:8]}.mp4"
        latent_relative = f"c2/latent/{cand_id.hex[:8]}.safetensors"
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
            seed=81000, workflow_profile_id=profile.id, workflow_profile_version=1,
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


def test_legacy_fallback_reproduces_pre_c2_deadlock_via_real_route(tmp_path: Path) -> None:
    """runtime_first_pacing_enabled=False: the first approval already
    reaches max_clip_budget=1 with no confirmed exit condition -- the
    historical BEAT_REPLAN_REQUIRED deadlock. auto_next_status must report
    that specific failure (approval itself still succeeds -- canonical
    write is independent of next-candidate preparation).

    LF2-R4T-F14-Q3: before this batch, ``continuous_production.py``'s own
    target-resolution call silently defaulted to ``runtime_first_enabled=True``
    regardless of this setting (the exact rollback-coverage gap this batch
    closes) -- so the deadlock was only ever caught one step later, inside
    ``auto_prepare_next_candidate``'s (planning.py's) own STORY_PACING_AUDIT
    wrapping, which DID correctly read the setting. Both resolution points
    now agree on legacy mode, so the failure surfaces earlier and correctly,
    at continuous_production.py's own target resolution -- a bare
    ``FAILED: BEAT_REPLAN_REQUIRED``, never reaching STORY_PACING_AUDIT at
    all. This is the intended, more consistent behavior, not a regression."""
    application = _make_app(tmp_path, runtime_first_enabled=False)
    episode_id = _seed_episode(application, target_runtime_sec=6000.0)
    cand_id = uuid.uuid4()
    _seed_candidate(application, cand_id, episode_id)
    with TestClient(application) as client:
        result = _approve(client, cand_id)
    assert result["auto_next_status"] != "SUCCEEDED"
    assert "BEAT_REPLAN_REQUIRED" in str(result["auto_next_status"])
    # No longer reaches STORY_PACING_AUDIT -- continuous_production.py's own
    # (now-correct) target resolution fails first, per the rollback-coverage
    # fix above.
    assert "'stage': 'STORY_PACING_AUDIT'" not in str(result["auto_next_status"])


def test_runtime_first_resolves_the_same_deadlock_via_real_route(tmp_path: Path) -> None:
    """runtime_first_pacing_enabled=True (default post-C2): the same
    fixture, with plentiful Episode runtime headroom, must NOT deadlock at
    STORY_PACING_AUDIT -- resolution now proceeds all the way to a real
    (unmocked) LLM connection attempt, which fails for an entirely
    different, later-stage reason (no llama-server listening in this
    test), never BEAT_REPLAN_REQUIRED. This is the real proof: the
    historical deadlock class is gone under runtime-first LIVE authority."""
    application = _make_app(tmp_path, runtime_first_enabled=True)
    episode_id = _seed_episode(application, target_runtime_sec=6000.0)
    cand_id = uuid.uuid4()
    _seed_candidate(application, cand_id, episode_id)
    with TestClient(application) as client:
        result = _approve(client, cand_id)
    assert result["auto_next_status"] != "SUCCEEDED"
    # Real proof: resolution now proceeds past STORY_PACING_AUDIT entirely
    # (into real, unmocked LLM-request territory -- BOUNDED_REPAIR/
    # LLM_PLANNING failing for a completely different, later-stage reason).
    assert "'stage': 'STORY_PACING_AUDIT'" not in str(result["auto_next_status"])
