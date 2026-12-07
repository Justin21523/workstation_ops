"""Unit tests for H3-3c-2 Phase 1c (latent/MP4 coordinate alignment + anti-orphan turn split)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from h3_studio.db.models import Candidate, CandidateSpeechWindow, Clip, EpisodePromptSetting
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.planning.h3_prompt_v3.compiler import compile_v31
from h3_studio.planning.h3_prompt_v3.coverage import check_v31
from h3_studio.planning.h3_prompt_v3.turns import expand_spec
from h3_studio.production import episode_assembly as assembly
from h3_studio.production.candidate_generation import (
    CandidateGenerationRequest,
    SceneTransitionMode,
    prepare_candidate_generation,
)
from h3_studio.production.latent_trim import (
    compute_trim_cut,
    compute_trim_cut_coords,
    ensure_candidate_trim_latent,
    read_latent_video_frames,
    slice_av_latent,
)
from tests.test_h3_3b5_a1 import _seed_two_clip_episode, _write_synthetic_av_latent
from tests.test_h3_prompt_v31 import CAST, inputs, spec


def _make_blank_mp4(path: Path, frames: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c=black:s=64x64:r=24:d={frames / 24.0:.6f}",
            "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={frames / 24.0:.6f}",
            "-frames:v", str(frames), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(path),
        ],
        check=True,
    )


def test_compute_trim_cut_coords_aligns_ctx_0_5_22() -> None:
    # ctx=0 (START): 141 latent == 141 mp4
    f_lat0, f_mp40, tv0, _ = compute_trim_cut_coords(3.70, 42, source_context_frames=0)
    assert (f_lat0, f_mp40, tv0) == (107, 107, 32)
    assert compute_trim_cut(3.70, 42, source_context_frames=0) == (107, 32, 178)

    # ctx=5 (SPEAKER_FIX 5/5): speech_out=4.90 -> ceil((4.9+0.25)*24)=124; +5=129 -> grid 141 latent / 136 mp4
    f_lat5, f_mp45, tv5, _ = compute_trim_cut_coords(4.90, 42, source_context_frames=5)
    assert (f_lat5, f_mp45, tv5) == (141, 136, 42)
    # speech_out=4.20 -> ceil(4.45*24)=107; +5=112 -> grid 124 latent / 119 mp4
    f_lat5b, f_mp45b, tv5b, _ = compute_trim_cut_coords(4.20, 42, source_context_frames=5)
    assert (f_lat5b, f_mp45b, tv5b) == (124, 119, 37)
    assert f_mp45b / 24.0 >= 4.20 + 0.25

    # ctx=22 (legacy CONTINUE 22): speech_out=3.50 -> ceil(3.75*24)=90; +22=112 -> grid 124 latent / 102 mp4
    f_lat22, f_mp422, tv22, _ = compute_trim_cut_coords(3.50, 42, source_context_frames=22)
    assert (f_lat22, f_mp422, tv22) == (124, 102, 37)
    assert f_mp422 / 24.0 >= 3.50 + 0.25

    with pytest.raises(ValueError):
        compute_trim_cut_coords(1.0, 7, source_context_frames=22)


def test_cross_validation_records_metadata_and_propagates_mp4_cut(session, tmp_path: Path) -> None:
    _clip1, clip2, cand1, ref, ending = _seed_two_clip_episode(session, tmp_path / "ep", compiler="v3")
    # Make cand1 a 5-frame continuation clip: latent=141 frames, real MP4=136 frames
    mp4_136 = tmp_path / "ep" / "canonical_136.mp4"
    _make_blank_mp4(mp4_136, 136)
    cand1.video_context = 5
    cand1.canonical_video_path = str(mp4_136)
    cand1.workflow_snapshot_json = {"metadata": {"workflow_mode": "SPEAKER_FIX"}}
    win = CandidateSpeechWindow(candidate_id=cand1.id, speech_in=0.4, speech_out=4.20, words_json=[])
    session.add(win)
    session.flush()

    f_cut, trim_path = ensure_candidate_trim_latent(session, cand1, speech_out=4.20)
    assert f_cut == 124 and trim_path is not None and Path(trim_path).is_file()
    assert read_latent_video_frames(Path(trim_path)) == 124
    tm = cand1.output_metadata_json["trim_metadata"]
    assert tm["trim_cut_frames"] == 124
    assert tm["source_context_frames"] == 5
    assert tm["trim_cut_mp4_frames"] == 119
    assert tm["mp4_frames"] == 136
    session.commit()

    from h3_studio.domain.enums import ReferenceSlotKind
    from h3_studio.production.candidate_generation import ReferenceInjection
    from tests.test_h3_3b5_a1 import WorkflowProfile, valid_contract_kwargs, mock_workflow_injector

    cont_profile = session.query(WorkflowProfile).filter_by(key="cont_p", project_id=clip2.episode.project_id).one()
    req = CandidateGenerationRequest(
        clip_id=clip2.id,
        workflow_profile_id=cont_profile.id,
        seed=7,
        output_prefix="v/clip2",
        latent_prefix="l/clip2",
        references=(
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE,
                slot_index=1,
                input_path="project/luca.png",
                reference_id=str(ref.id),
                role="CHARACTER",
                speaker_key="a",
                subject_key="a",
            ),
        ),
        video_context=22,
        audio_context=22,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        **valid_contract_kwargs(workflow_role="CONTINUE", previous_ending=ending),
    )
    prepared = prepare_candidate_generation(
        session, mock_workflow_injector(workflow_mode="CONTINUE", video_context=22, audio_context=22), req
    )
    tc = prepared.candidate.workflow_snapshot_json["metadata"]["continuity_contract"]["trim_continuation"]
    assert tc["trim_cut_frames"] == 124
    assert tc["source_context_frames"] == 5
    assert tc["trim_cut_mp4_frames"] == 119


def test_assembly_locks_trim_cut_mp4_and_supports_legacy_latent_mp4_diff(tmp_path: Path) -> None:
    # 1. Explicit trim_cut_mp4_frames
    media_new = [
        {
            "clip_index": 2,
            "candidate_id": "prev-new",
            "duration_sec": 136 / 24.0,
            "trim": {"start_sec": 0.0, "end_sec": 5.0, "removed_head_sec": 0.0, "removed_tail_sec": 0.0},
        },
        {
            "clip_index": 3,
            "candidate_id": "curr-new",
            "duration_sec": 136 / 24.0,
            "trim": {"start_sec": 0.0, "end_sec": 5.0, "removed_head_sec": 0.0, "removed_tail_sec": 0.0},
            "trim_continuation": {
                "active": True,
                "source_candidate_id": "prev-new",
                "trim_cut_frames": 124,
                "source_context_frames": 5,
                "trim_cut_mp4_frames": 119,
            },
        },
    ]
    assembly._apply_trim_aware_joins(media_new)
    assert media_new[0]["trim_locked_end"] is True
    assert media_new[0]["trim"]["trim_cut_mp4_frames"] == 119
    assert round(media_new[0]["trim"]["end_sec"] * 24) == 119

    # 2. Legacy fallback: no trim_cut_mp4_frames, infer offset = latent_frames (141) - raw_mp4_frames (136) = 5
    lat_141 = _write_synthetic_av_latent(tmp_path / "legacy.safetensors", t_v=42, t_a=235)
    mp4_136 = tmp_path / "legacy_136.mp4"
    _make_blank_mp4(mp4_136, 136)
    media_legacy = [
        {
            "clip_index": 2,
            "candidate_id": "prev-legacy",
            "path": str(mp4_136),
            "duration_sec": 136 / 24.0,
            "trim": {"start_sec": 0.0, "end_sec": 5.0, "removed_head_sec": 0.0, "removed_tail_sec": 0.0},
        },
        {
            "clip_index": 3,
            "candidate_id": "curr-legacy",
            "duration_sec": 136 / 24.0,
            "trim": {"start_sec": 0.0, "end_sec": 5.0, "removed_head_sec": 0.0, "removed_tail_sec": 0.0},
            "trim_continuation": {
                "active": True,
                "source_candidate_id": "prev-legacy",
                "trim_cut_frames": 124,
                "canonical_latent_path": str(lat_141),
            },
        },
    ]
    assembly._apply_trim_aware_joins(media_legacy)
    assert media_legacy[0]["trim"]["trim_cut_mp4_frames"] == 119
    assert round(media_legacy[0]["trim"]["end_sec"] * 24) == 119


def test_turns_avoids_1_2_word_orphan_splits_while_preserving_independent_shorts() -> None:
    s = spec(
        ("s1", 'I worry because last time you were "sure" we ended up in Bruno\'s basement for three days!'),
        ("s2", "WHAT?!"),
        ("s1", "No."),
    )
    segments = expand_spec(s, CAST, "auto", context_frames=5, max_total_frames=141)
    s1_first_texts = [
        seg["spec"]["dialogue_turns"][0]["text"]
        for seg in segments[: -2]
    ]
    assert len(s1_first_texts) >= 2
    for piece in s1_first_texts:
        assert len(piece.split()) >= 3, f"orphan short chunk produced: {piece!r}"
    for seg in segments:
        assert seg["estimated_frames"] <= 141
        out = compile_v31(
            seg["spec"],
            inputs(compiler="r5-v3.4", mode="START" if seg["role"] == "START" else "CONTINUE", context_frames=0 if seg["role"] == "START" else 5),
        )
        assert not out["split_required"]
        assert check_v31(seg["spec"], out) == []
    # Independent short sentences in the script remain intact
    assert segments[-2]["spec"]["dialogue_turns"][0]["text"] == "WHAT?!"
    assert segments[-1]["spec"]["dialogue_turns"][0]["text"] == "No."
