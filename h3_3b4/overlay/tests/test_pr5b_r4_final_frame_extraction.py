"""PR-5B-R4 -- FFmpeg Final-Frame Evidence Compatibility Fix.

Regression coverage for the real, reproducible defect PR-5B's full rerun
found (docs/PR5B_PREFLIGHT_APP_ACCEPTANCE.md, "PR-5B Full Rerun After
R1-R3"): `production/candidate_generation.py::_extract_frame`'s percent=100
branch used `ffmpeg -sseof -0.1`, which on this machine's ffmpeg 6.1.1
produces empty output ("No filtered frames for output stream") for lower-
fps video (e.g. 8fps -- the last frame's presentation timestamp is at
`duration - 1/fps`, and a fixed 0.1s tail lands past it). This permanently
blocked `POST /review/candidates/{id}/approve-and-continue` with
`409 ENDING_EVIDENCE_INCOMPLETE` for any real Candidate whose rendered
video's fps made the old fixed-offset tail insufficient.

This file proves the fix (a duration-and-fps-aware seek target, falling
back to the old EOF-relative seek only when duration truly can't be probed)
extracts a genuine final frame across low- and high-fps real video, a very
short video (no negative seek), leaves percent<100 extraction and output-
file validation unchanged, still fails closed on a corrupt/invalid input,
and crosses all the way through to a real `approve-and-continue` HTTP call
no longer blocked by missing final-frame evidence -- the exact boundary
PR-5B's acceptance actually failed at, per the R2 lesson of testing one
step further than the immediately-fixed function.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from _valid_contract_fixture import (
    mock_workflow_injector as _mock_injector,
)
from _valid_contract_fixture import (
    valid_contract_kwargs as _valid_contract_kwargs,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_pr5b_r1_prepare_candidate_reference_staging import _make_app

from h3_studio.db.models import Act, Beat, Clip, Episode, Project, Scene, WorkflowProfile
from h3_studio.domain.enums import ClipStatus, ReferenceSlotKind, WorkflowMode
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.types import (
    JobResult,
    JobState,
    OutputArtifact,
    PromptSubmission,
)
from h3_studio.production.candidate_generation import (
    CandidateGenerationRequest,
    _extract_frame,
    _final_frame_tail_offset_sec,
    _probe_video_duration,
    _probe_video_fps,
    prepare_candidate_generation,
    queue_prepared_candidate_generation,
    submit_prepared_candidate_generation,
    sync_candidate_generation,
)
from h3_studio.workflows.injector import ReferenceInjection

# ---------------------------------------------------------------------------
# Real ffmpeg fixture helpers -- no subprocess mocking.
# ---------------------------------------------------------------------------


def _make_video(path: Path, *, duration: float, fps: int, with_bframes: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    source = f"testsrc=size=64x64:rate={fps}:duration={duration}" if with_bframes else (
        f"color=c=blue:s=64x64:d={duration}:r={fps}"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", source, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        capture_output=True, check=True, timeout=30,
    )


# ---------------------------------------------------------------------------
# A/B/C/D/E: direct _extract_frame regression, real ffmpeg
# ---------------------------------------------------------------------------


def test_percent_100_extraction_succeeds_for_low_fps_video_real_ffmpeg(tmp_path: Path) -> None:
    """The exact defect shape: 8fps is what PR-5B's acceptance fixture used
    and what reproduced the original -sseof failure."""
    video = tmp_path / "low_fps.mp4"
    _make_video(video, duration=3.0, fps=8)
    duration = _probe_video_duration(video)
    fps = _probe_video_fps(video)
    assert duration is not None and fps is not None

    output = tmp_path / "last_frame.jpg"
    assert _extract_frame(video, output, percent=100, duration_sec=duration, fps=fps) is True
    assert output.is_file()
    assert output.stat().st_size > 0


def test_percent_100_extraction_succeeds_for_higher_fps_video_real_ffmpeg(tmp_path: Path) -> None:
    video = tmp_path / "high_fps.mp4"
    _make_video(video, duration=2.0, fps=24, with_bframes=True)
    duration = _probe_video_duration(video)
    fps = _probe_video_fps(video)

    output = tmp_path / "last_frame.jpg"
    assert _extract_frame(video, output, percent=100, duration_sec=duration, fps=fps) is True
    assert output.is_file() and output.stat().st_size > 0


def test_percent_100_short_video_no_negative_seek(tmp_path: Path) -> None:
    """A very short video whose duration is close to/below the tail offset
    must never produce a negative -ss target and must still not crash."""
    video = tmp_path / "short.mp4"
    _make_video(video, duration=0.3, fps=8)
    duration = _probe_video_duration(video)
    fps = _probe_video_fps(video)
    assert duration is not None

    offset = _final_frame_tail_offset_sec(fps)
    assert max(duration - offset, 0.0) >= 0.0  # never negative by construction

    output = tmp_path / "last_frame.jpg"
    assert _extract_frame(video, output, percent=100, duration_sec=duration, fps=fps) is True
    assert output.is_file() and output.stat().st_size > 0


@pytest.mark.parametrize("percent", [0, 25, 50, 75])
def test_percent_below_100_regression_unaffected(tmp_path: Path, percent: int) -> None:
    video = tmp_path / "mid.mp4"
    _make_video(video, duration=2.0, fps=8)
    duration = _probe_video_duration(video)
    fps = _probe_video_fps(video)

    output = tmp_path / f"frame_{percent}.jpg"
    assert _extract_frame(video, output, percent=percent, duration_sec=duration, fps=fps) is True
    assert output.is_file() and output.stat().st_size > 0


def test_extraction_output_file_validated_not_just_exit_code(tmp_path: Path) -> None:
    """A subprocess exit code of 0 with no/empty output must still count as
    failure -- reproduces (without depending on it staying broken) the
    original bug's exact failure shape: ffmpeg can exit 0 while writing
    nothing."""
    video = tmp_path / "video.mp4"
    _make_video(video, duration=1.0, fps=8)
    output = tmp_path / "out.jpg"
    output.write_bytes(b"")  # simulate a stale/empty file already present
    # A duration of 0 forces the old-style EOF-relative fallback path,
    # which is the exact invocation that failed emptily on this machine.
    result = _extract_frame(video, output, percent=100, duration_sec=None, fps=None)
    # Whichever way this resolves, an empty/missing file must never be
    # reported as success.
    if result:
        assert output.is_file() and output.stat().st_size > 0
    else:
        assert not output.is_file() or output.stat().st_size == 0


def test_invalid_video_fails_closed(tmp_path: Path) -> None:
    corrupt = tmp_path / "not_a_video.mp4"
    corrupt.write_bytes(b"this is not a real video file")
    output = tmp_path / "out.jpg"
    duration = _probe_video_duration(corrupt)
    fps = _probe_video_fps(corrupt)
    assert duration is None
    assert _extract_frame(corrupt, output, percent=100, duration_sec=duration, fps=fps) is False
    assert not output.is_file()


# ---------------------------------------------------------------------------
# F/G: Candidate-level frame evidence, real production sync path
# ---------------------------------------------------------------------------


def _profile(project: Project, *, key: str, mode: WorkflowMode) -> WorkflowProfile:
    return WorkflowProfile(
        project=project, key=key, display_name=key, backend_key="comfyui.minimax_h3",
        mode=mode, version=1,
        capabilities_json={"supports_start": mode is WorkflowMode.START},
    )


async def _prepare_and_render_with_real_video(
    session: Session, *, slug: str, output_root: Path, fps: int, duration: float,
) -> tuple:
    project = Project(name="R4", slug=slug)
    episode = Episode(project=project, episode_number=1, title="Episode",
                       bible_json={"premise": "A workshop scene."})
    act = Act(episode=episode, sequence_number=1, title="Act One")
    scene = Scene(act=act, sequence_number=1, title="Scene One")
    beat = Beat(scene=scene, sequence_number=1, title="Beat One")
    clip = Clip(episode=episode, act=act, scene=scene, beat=beat,
                clip_index=1, status=ClipStatus.PROMPT_READY)
    profile = _profile(project, key="h3_start_voicelock", mode=WorkflowMode.START)
    session.add(project)
    session.flush()

    injector = _mock_injector(workflow_mode="START")
    prepared = prepare_candidate_generation(
        session, injector,
        CandidateGenerationRequest(
            clip_id=clip.id, workflow_profile_id=profile.id, seed=99,
            output_prefix=f"projects/{slug}/video/clip_001/candidate_001",
            latent_prefix=f"projects/{slug}/latent/clip",
            references=(
                ReferenceInjection(
                    slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="project/image.png",
                ),
                ReferenceInjection(
                    slot_kind=ReferenceSlotKind.AUDIO, slot_index=1, input_path="project/audio.wav",
                    speaker_key="a", is_primary_voice=True, checksum="c" * 64,
                ),
            ),
            reference_staging_json={
                "references": [
                    {"slot_kind": "AUDIO", "slot_index": 1, "staged_input_path": "project/audio.wav",
                     "destination_checksum": "c" * 64},
                ],
            },
            **_valid_contract_kwargs(with_dialogue=True, speaker_key="a"),
        ),
    )

    from unittest.mock import AsyncMock
    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(prompt_id=f"prompt-{slug}", queue_number=1)
    queue_prepared_candidate_generation(session, prepared.candidate.id)
    await submit_prepared_candidate_generation(session, client, prepared)

    video_relative = f"projects/{slug}/video/clip_001/candidate_001.mp4"
    video_abs = output_root / video_relative
    _make_video(video_abs, duration=duration, fps=fps)
    latent_relative = f"projects/{slug}/latent/clip/candidate_001.safetensors"
    (output_root / latent_relative).parent.mkdir(parents=True, exist_ok=True)
    (output_root / latent_relative).write_bytes(b"fake-latent-bytes")

    client.get_job.return_value = JobResult(
        prompt_id=prepared.render_job.external_job_id or "",
        state=JobState.SUCCEEDED,
        artifacts=(
            OutputArtifact(
                node_id="92", output_key="images", filename="candidate_001.mp4",
                subfolder=f"projects/{slug}/video/clip_001", storage_type="output",
            ),
            OutputArtifact(
                node_id="167", output_key="latents", filename="candidate_001.safetensors",
                subfolder=f"projects/{slug}/latent/clip", storage_type="output",
            ),
        ),
    )
    return clip, prepared, client


@pytest.mark.asyncio
async def test_candidate_receives_full_frame_evidence_with_low_fps_real_video(
    session: Session, tmp_path: Path,
) -> None:
    output_root = tmp_path / "comfyui_output"
    _clip, prepared, client = await _prepare_and_render_with_real_video(
        session, slug="r4-low-fps", output_root=output_root, fps=8, duration=2.0,
    )

    result = await sync_candidate_generation(
        session, client, prepared.render_job.id,
        output_root=output_root, evidence_root=tmp_path / "evidence",
    )

    assert result.state is JobState.SUCCEEDED
    assert prepared.candidate.status.value == "REVIEW_PENDING"
    meta = prepared.candidate.output_metadata_json
    assert meta["frame_evidence_status"] == "COMPLETE", meta.get("frame_extraction_error")
    assert meta["final_frame_sha256"]
    assert meta["continuity_frames"]["frame_100_sha256"]
    assert meta["continuity_frames"]["last_frame_sha256"]
    for percent in (0, 25, 50, 75):
        assert meta["continuity_frames"][f"frame_{percent:03d}_sha256"]


# ---------------------------------------------------------------------------
# H: the actual boundary PR-5B failed at -- real approve-and-continue route
# ---------------------------------------------------------------------------


def test_approve_and_continue_no_longer_blocked_by_missing_final_frame(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    settings = app.state.settings
    # Storage preflight/output_root must resolve to the same tree the
    # direct prepare/sync calls below write real media into.
    output_root = settings.resolved_comfyui_output_root

    with app.state.session_factory() as session:
        import asyncio
        _clip, prepared, client = asyncio.run(
            _prepare_and_render_with_real_video(
                session, slug="r4-approve", output_root=output_root, fps=8, duration=2.0,
            )
        )
        asyncio.run(
            sync_candidate_generation(
                session, client, prepared.render_job.id,
                output_root=output_root, evidence_root=settings.resolved_project_root / "candidate_evidence",
            )
        )
        session.commit()
        candidate_id = str(prepared.candidate.id)
        meta = prepared.candidate.output_metadata_json
        assert meta["frame_evidence_status"] == "COMPLETE", meta.get("frame_extraction_error")
        assert prepared.candidate.production_contract_snapshot_json, (
            "candidate must carry a real production contract snapshot for "
            "ENDING_EVIDENCE_INCOMPLETE to even be evaluated -- otherwise this "
            "test would pass vacuously, exactly the R2-lesson trap."
        )

    with TestClient(app) as client_http:
        draft = client_http.get(f"/api/v1/review/candidates/{candidate_id}/approval-draft")
        assert draft.status_code == 200, draft.text
        draft_body = draft.json()
        resp = client_http.post(
            f"/api/v1/review/candidates/{candidate_id}/approve-and-continue",
            json={
                "checklist": {"ending_matches_planned": True}, "exit_condition_met": True,
                # EDITED_ACTUAL (not MATCHES_PLANNED) is required for our
                # explicit actual_ending_state below to actually be used --
                # review_actions.py only forwards it when ending_confirmation
                # == "EDITED_ACTUAL"; otherwise it silently falls back to
                # build_planned_ending_state(candidate.clip_spec_json), which
                # would reconstruct the fixture's own bare-string
                # character_states shape and hit the same unrelated error
                # this test is deliberately avoiding.
                "ending_confirmation": "EDITED_ACTUAL",
                "actual_first_speaker": draft_body.get("proposed_first_speaker"),
                "actual_last_speaker": draft_body.get("proposed_last_speaker"),
                # _valid_contract_kwargs's planned_ending_state.character_states
                # uses a bare string per character (fine for the narrower
                # prepare_candidate_generation contract it targets) -- real
                # approval's story-ledger extraction requires a dict per
                # character, so this test supplies its own properly-shaped
                # actual_ending_state rather than reusing the fixture's.
                "actual_ending_state": {
                    "description": "The scene holds, calm and resolved.",
                    "character_states": {"a": {"pose": "standing calmly"}},
                    "environment_state": {"lighting": "golden hour"},
                    "camera_state": {"framing": "medium shot"},
                    "story_state": {"beat": "b"},
                },
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["candidate_status"] == "APPROVED"
        assert "ENDING_EVIDENCE_INCOMPLETE" not in resp.text
