"""Tests for H3-3c-1b same-scene continuity, 5/5 same-speaker continuation, empty-plate freeze exemption, and best-of-N selection."""

from __future__ import annotations

import subprocess
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from h3_studio.api.routes.prompt_v3 import OptionsRequest
from h3_studio.core.config import AppSettings
from h3_studio.db.models import (
    Candidate,
    Clip,
    ClipTurnPlan,
    Episode,
    EpisodePromptSetting,
    Project,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    SceneTransitionMode,
    WorkflowMode,
)
from h3_studio.planning.h3_prompt_v3.compiler import compile_v31
from h3_studio.planning.h3_prompt_v3.coverage import check_v31
from h3_studio.planning.h3_prompt_v3.expansion import join_plan, resolve_same_scene_continuity
from h3_studio.production.candidate_review import CandidateReviewError, select_candidate_for_review
from h3_studio.production.episode_assembly import validate_episode


def _seed_episode(session: Session, *, compiler: str = "v3", options: dict | None = None):
    proj = Project(slug=f"p-{uuid.uuid4().hex[:8]}", name="Test Project", settings_json={})
    ep = Episode(project=proj, episode_number=1, title="Test Ep", target_runtime_sec=60)
    session.add_all([proj, ep])
    session.flush()
    session.add(
        EpisodePromptSetting(
            episode_id=ep.id,
            prompt_compiler=compiler,
            default_scene_id="kitchen",
            options_json=options if options is not None else OptionsRequest().model_dump(),
        )
    )
    session.flush()
    return proj, ep


def test_options_default_same_speaker_short():
    opts = OptionsRequest()
    assert opts.same_speaker_context_mode == "short"


def test_join_plan_same_speaker_short_vs_legacy(session: Session):
    _, ep = _seed_episode(session, compiler="v3", options={"switch_mode": "short", "same_speaker_context_mode": "short"})
    c1 = Clip(episode=ep, clip_index=1, status=ClipStatus.ACCEPTED)
    c2 = Clip(episode=ep, clip_index=2, status=ClipStatus.PLANNED)
    session.add_all([c1, c2])
    session.flush()
    gid = uuid.uuid4()
    session.add_all([
        ClipTurnPlan(
            clip_id=c1.id, episode_id=ep.id, group_id=gid, segment_index=1, segment_count=2,
            reason="duration_split", speaker_key="s1", workflow_role="INHERIT", estimated_frames=80,
            spec_json={"dialogue_turns": [{"speaker_key": "s1", "text": "Hello."}]},
        ),
        ClipTurnPlan(
            clip_id=c2.id, episode_id=ep.id, group_id=gid, segment_index=2, segment_count=2,
            reason="duration_split", speaker_key="s1", workflow_role="CONTINUE", estimated_frames=80,
            spec_json={"dialogue_turns": [{"speaker_key": "s1", "text": "We stay close."}]},
        ),
    ])
    session.flush()

    plan2 = session.get(ClipTurnPlan, c2.id)
    assert join_plan(session, plan2) == ("SPEAKER_FIX", 5)

    setting = session.get(EpisodePromptSetting, ep.id)
    setting.options_json = {"switch_mode": "short", "same_speaker_context_mode": "legacy"}
    session.flush()
    assert join_plan(session, plan2) == ("CONTINUE", None)


def test_same_scene_entrance_uses_speaker_fix_5_and_emits_entrance_prose(session: Session):
    _, ep = _seed_episode(session, compiler="v3")
    c3 = Clip(episode=ep, clip_index=3, status=ClipStatus.ACCEPTED, actual_last_speaker="s3")
    session.add(c3)
    session.flush()
    cand3 = Candidate(
        clip=c3,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        clip_spec_json={"present_subject_keys": ["s1", "s3"], "last_speaker": "s3"},
    )
    session.add(cand3)
    session.flush()
    c3.canonical_candidate_id = cand3.id
    c4 = Clip(episode=ep, clip_index=4, status=ClipStatus.PLANNED)
    session.add(c4)
    session.flush()

    packet = SimpleNamespace(scene_transition_authority=SceneTransitionMode.SAME_SCENE_CONTINUATION)
    spec4 = {
        "purpose": "entrance",
        "story_intent": "third character enters",
        "style": "Warm 3D feature animation look.",
        "continuity": "Continuous kitchen lighting.",
        "camera": "Medium group shot",
        "actions": "Everyone stands around the rustic table.",
        "audio": "Quiet kitchen interior.",
        "ending_state": "All three look across the table.",
        "present_subject_keys": ["s1", "s2", "s3"],
        "dialogue_turns": [{"order": 1, "speaker_key": "s2", "text": "Wait for me!"}],
        "shot_plan": "cut",
    }
    role, ctx, _ = resolve_same_scene_continuity(session, c4, spec4, packet, None, None)
    assert (role, ctx) == ("SPEAKER_FIX", 5)

    new_scene_packet = SimpleNamespace(scene_transition_authority=SceneTransitionMode.NEW_SCENE_REESTABLISH)
    role_ns, ctx_ns, _ = resolve_same_scene_continuity(session, c4, spec4, new_scene_packet, "START", None)
    assert (role_ns, ctx_ns) == ("START", None)

    setting = session.get(EpisodePromptSetting, ep.id)
    setting.prompt_compiler = "off"
    session.flush()
    role_off, ctx_off, _ = resolve_same_scene_continuity(session, c4, spec4, packet, None, None)
    assert (role_off, ctx_off) == (None, None)

    inputs = {
        "characters": [
            {"character_id": "luca", "speaker_key": "s1", "name": "Luca", "possessive": "his",
             "appearance": "brown hair", "marker": "the boy in the plaid shirt"},
            {"character_id": "alberto", "speaker_key": "s2", "name": "Alberto", "possessive": "his",
             "appearance": "brown cap", "marker": "the boy in the yellow tank top"},
            {"character_id": "marta_test", "speaker_key": "s3", "name": "Marta", "possessive": "her",
             "appearance": "silver bun", "marker": "the woman in the green apron"},
        ],
        "scene": {
            "scene_id": "kitchen",
            "location": "a cozy rustic kitchen",
            "time_of_day": "night",
            "lighting": "warm hanging lamp",
            "landmarks": "",
            "ambience": "Quiet kitchen at night.",
            "people_policy": "cast_only",
            "default_blocking": {},
        },
        "mode": "CONTINUE",
        "compiler": "r5-v3.4",
        "planned_frames": 124,
        "context_frames": 5,
        "previous_present_keys": ["s1", "s3"],
        "settings": {"lead_style": "budget", "empty_style": "positive", "allow_multi_voice": False},
        "voice_seconds": {"s1": 6.0, "s2": 6.0, "s3": 8.4},
    }
    compiled = compile_v31(spec4, inputs)
    assert check_v31(spec4, compiled) == []
    assert "enters naturally from the side into the same setting, joining <Subject 2> and <Subject 3>." in compiled["prompt"]
    assert "The camera cuts cleanly into this framing." not in compiled["prompt"]
    assert "<Picture 1>" in compiled["prompt"] and "<Picture 2>" in compiled["prompt"] and "<Picture 3>" in compiled["prompt"]


def test_empty_plate_freeze_exempt_only_when_v3_enabled(session: Session, tmp_path):
    proj, ep = _seed_episode(session, compiler="v3")
    wf = WorkflowProfile(
        project=proj,
        key="h3_empty_fl2va_i2v",
        display_name="Empty FL2VA",
        backend_key="comfyui.minimax_h3",
        mode=WorkflowMode.START,
        version=1,
        capabilities_json={"supports_start": True, "supports_continue": False, "supports_motion_context": False},
    )
    session.add(wf)
    session.flush()

    settings = AppSettings(project_root=tmp_path)
    vid_root = settings.resolved_canonical_video_root
    lat_root = settings.resolved_canonical_latent_root
    vid_root.mkdir(parents=True, exist_ok=True)
    lat_root.mkdir(parents=True, exist_ok=True)
    vid = vid_root / "static.mp4"
    lat = lat_root / "static.safetensors"
    lat.write_bytes(b"latent")
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=gray:s=64x64:r=24:d=1.2",
            "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
            "-t", "1.2", "-c:v", "libx264", "-c:a", "aac", str(vid),
        ],
        check=True,
    )

    clip = Clip(episode=ep, clip_index=1, status=ClipStatus.ACCEPTED)
    session.add(clip)
    session.flush()
    cand = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        workflow_profile=wf,
        canonical_video_path=str(vid),
        canonical_latent_path=str(lat),
        workflow_snapshot_json={"metadata": {"workflow_mode": "START", "workflow_profile_key": "h3_empty_fl2va_i2v"}},
        qc_review_json={"v31": {"empty_plate": True}},
        clip_spec_json={"dialogue_turns": []},
    )
    session.add(cand)
    session.flush()
    clip.canonical_candidate_id = cand.id
    session.flush()

    report_v3 = validate_episode(session, ep, settings, selected_clips=[clip])
    assert report_v3["passed"] is True, report_v3
    assert any("empty_plate" in w for w in report_v3["warnings"])

    setting = session.get(EpisodePromptSetting, ep.id)
    setting.prompt_compiler = "off"
    session.flush()
    report_off = validate_episode(session, ep, settings, selected_clips=[clip])
    assert report_off["passed"] is False
    assert any("freeze events" in f for f in report_off["critical_failures"])


def test_select_candidate_for_review_restores_best_sibling_and_blocks_canonical(session: Session):
    _, ep = _seed_episode(session, compiler="v3")
    clip = Clip(episode=ep, clip_index=1, status=ClipStatus.REVIEW_PENDING)
    session.add(clip)
    session.flush()
    now = datetime.now(UTC).replace(tzinfo=None)
    c1 = Candidate(
        clip=clip, candidate_number=1, status=CandidateStatus.REJECTED,
        rejection_reason="fail 1", rejected_at=now, rendered_at=now,
    )
    c2 = Candidate(
        clip=clip, candidate_number=2, status=CandidateStatus.REVIEW_PENDING,
        rendered_at=now,
    )
    session.add_all([c1, c2])
    session.flush()

    restored = select_candidate_for_review(session, c1.id, review_notes="best of 2")
    assert restored.status is CandidateStatus.REVIEW_PENDING
    assert restored.rejection_reason is None
    assert restored.review_notes == "best of 2"
    session.refresh(c2)
    assert c2.status is CandidateStatus.REJECTED

    clip.canonical_candidate_id = c1.id
    session.flush()
    with pytest.raises(CandidateReviewError):
        select_candidate_for_review(session, c2.id)
