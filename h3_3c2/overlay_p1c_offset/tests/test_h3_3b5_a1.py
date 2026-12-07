"""H3-3b5 Step 2 (A1): trim-aware AV latent continuation unit tests (CPU-only)."""

from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from h3_studio.db.base import Base
from h3_studio.core.config import get_settings
from h3_studio.db.models import (
    Candidate,
    CandidateSpeechWindow,
    Clip,
    Episode,
    EpisodePromptSetting,
    Project,
    Reference,
    WorkflowProfile,
)
from h3_studio.db.session import create_database_engine
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceMediaType,
    ReferenceSlotKind,
    SceneTransitionMode,
    WorkflowMode,
)
from h3_studio.production import episode_assembly as assembly
from h3_studio.production.candidate_generation import (
    CandidateGenerationRequest,
    prepare_candidate_generation,
)
from h3_studio.production.latent_trim import (
    compute_trim_cut,
    ensure_candidate_trim_latent,
    slice_av_latent,
)
from h3_studio.workflows.injector import ReferenceInjection
from tests._valid_contract_fixture import mock_workflow_injector, valid_contract_kwargs


def _write_synthetic_av_latent(path: Path, *, t_v: int = 42, t_a: int = 235) -> Path:
    """Create a valid little-endian float32 H3 AV safetensors file without external deps."""
    import array

    v_shape = [1, 24, t_v, 4, 4]
    a_shape = [1, 32, 2, t_a]
    v_count = 1 * 24 * t_v * 4 * 4
    a_count = 1 * 32 * 2 * t_a
    v_bytes = array.array("f", ((i % 97) * 0.01 for i in range(v_count))).tobytes()
    a_bytes = array.array("f", (((i % 53) - 26) * 0.01 for i in range(a_count))).tobytes()
    header = {
        "__metadata__": {"format": "h3_motion_context_av_v1", "custom_tag": "preserve_me"},
        "audio": {"dtype": "F32", "shape": a_shape, "data_offsets": [0, len(a_bytes)]},
        "video": {"dtype": "F32", "shape": v_shape, "data_offsets": [len(a_bytes), len(a_bytes) + len(v_bytes)]},
    }
    hdr_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    pad = (-len(hdr_bytes)) % 8
    if pad:
        hdr_bytes += b" " * pad
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        f.write(struct.pack("<Q", len(hdr_bytes)))
        f.write(hdr_bytes)
        f.write(a_bytes)
        f.write(v_bytes)
    return path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_compute_trim_cut_17g_plus_5_grid() -> None:
    assert compute_trim_cut(0.4, 42) == (22, 7, 37)
    # 2.1 + 0.25s = 2.35s = 56.4 frames -> ceil=57 -> next 17g+5 grid is 73
    assert compute_trim_cut(2.1, 42) == (73, 22, 122)
    assert compute_trim_cut(3.5, 42) == (90, 27, 150)
    assert compute_trim_cut(5.85, 42) == (141, 42, 235)
    with pytest.raises(ValueError):
        compute_trim_cut(1.0, 41)


def test_slice_av_latent_preserves_canonical_and_passes_comfyui_tails(tmp_path: Path) -> None:
    src = _write_synthetic_av_latent(tmp_path / "canonical" / "clip_000001.safetensors", t_v=42, t_a=235)
    src_sha = _sha256(src)

    # Full-length speech should not produce a redundant copy
    f_full, dest_full = slice_av_latent(src, speech_out=5.85)
    assert f_full == 141 and dest_full is None
    assert _sha256(src) == src_sha

    # Shorter speech creates an isolated derived file in trims/ and leaves canonical untouched
    f_cut, dest = slice_av_latent(src, speech_out=2.1, candidate_tag="cand_abc")
    assert f_cut == 73 and dest is not None and dest.is_file()
    assert dest.parent.name == "trims" and dest != src
    assert _sha256(src) == src_sha

    # Verify with real ComfyUI MiniMaxH3MotionContextLoadLatent / _video_tail_from_latent / _audio_tail_from_latent
    comfy_py = Path("/mnt/c/ai_tools/comfyui-next/venv/bin/python")
    if comfy_py.exists():
        script = f"""
import importlib.util, sys, types
sys.argv = ["test", "--cpu"]
sys.path.insert(0, "/mnt/c/ai_tools/comfyui-next")
import comfy.cli_args
comfy.cli_args.args.cpu = True
from safetensors import safe_open
pkg = types.ModuleType("mc_test")
pkg.__path__ = ["/mnt/c/ai_tools/comfyui-next/custom_nodes/ComfyUI-H3-Motion-Context"]
sys.modules["mc_test"] = pkg
spec = importlib.util.spec_from_file_location("mc_test.nodes", "/mnt/c/ai_tools/comfyui-next/custom_nodes/ComfyUI-H3-Motion-Context/nodes.py")
nodes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nodes)
with safe_open({str(dest)!r}, framework="pt", device="cpu") as st:
    meta = st.metadata()
    assert meta["format"] == "h3_motion_context_av_v1"
    assert meta["custom_tag"] == "preserve_me"
    assert meta["trim_cut_frames"] == "73"
loaded = nodes.MiniMaxH3MotionContextLoadLatent().load({str(dest)!r}, clip_index=1)[0]
v, a = loaded["samples"]
assert tuple(v.shape) == (1, 24, 22, 4, 4)
assert tuple(a.shape) == (1, 32, 2, 122)
for ctx in (5, 22):
    blocks, _offs, covered = nodes._video_tail_from_latent(loaded, ctx)
    _a_tail, _rt, overhang = nodes._audio_tail_from_latent(loaded, ctx)
    assert covered == ctx and len(blocks) in (2, 7)
    assert -0.5 < overhang < 0.5
"""
        env = {**os.environ, "CUDA_VISIBLE_DEVICES": ""}
        done = subprocess.run([str(comfy_py), "-c", script], capture_output=True, text=True, env=env, timeout=30)
        assert done.returncode == 0, done.stderr


def _seed_two_clip_episode(
    session: Session, tmp_path: Path, *, compiler: str
) -> tuple[Clip, Clip, Candidate, Reference, dict[str, object]]:
    project = Project(slug=f"proj-{compiler}", name="Proj", settings_json={})
    episode = Episode(project=project, episode_number=1, title="Ep1", target_runtime_sec=60)
    profile_start = WorkflowProfile(
        project=project, key="start_p", display_name="Start", backend_key="comfyui.minimax_h3",
        mode=WorkflowMode.START, version=1,
        capabilities_json={"supports_start": True, "supports_continue": False, "supports_motion_context": False},
    )
    profile_cont = WorkflowProfile(
        project=project, key="cont_p", display_name="Cont", backend_key="comfyui.minimax_h3",
        mode=WorkflowMode.CONTINUE, version=1,
        capabilities_json={"supports_start": False, "supports_continue": True, "supports_motion_context": True},
    )
    ref = Reference(
        project=project, key="luca_pic", media_type=ReferenceMediaType.IMAGE,
        source_uri="managed:luca", managed_path=str(tmp_path / "luca.png"), checksum="imgsha", is_locked=True,
    )
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "luca.png").write_bytes(b"png")
    session.add_all([project, episode, profile_start, profile_cont, ref])
    session.flush()

    video1 = tmp_path / "canonical" / "clip_000001.mp4"
    video1.parent.mkdir(parents=True, exist_ok=True)
    video1.write_bytes(b"mp4bytes")
    latent1 = _write_synthetic_av_latent(tmp_path / "canonical" / "clip_000001.safetensors", t_v=42, t_a=235)

    ending = {
        "description": "The harbor is calm, evening light fading.",
        "environment_state": {"lighting": "fading evening light"},
        "evidence": {"rendered_video_sha256": "v" * 64, "final_frame_sha256": "f" * 64},
    }
    clip1 = Clip(episode=episode, clip_index=1, status=ClipStatus.ACCEPTED, actual_ending_state_json=ending)
    session.add(clip1)
    session.flush()
    cand1 = Candidate(
        clip=clip1, candidate_number=1, status=CandidateStatus.APPROVED,
        workflow_profile=profile_start, canonical_video_path=str(video1),
        canonical_latent_path=str(latent1),
    )
    session.add(cand1)
    session.flush()
    clip1.canonical_candidate_id = cand1.id
    episode.last_canonical_clip_id = clip1.id

    clip2 = Clip(episode=episode, clip_index=2, status=ClipStatus.PROMPT_READY, previous_canonical_clip_id=clip1.id)
    session.add(clip2)
    session.add(EpisodePromptSetting(episode_id=episode.id, prompt_compiler=compiler))
    session.flush()
    return clip1, clip2, cand1, ref, ending


def test_candidate_generation_prefers_trimmed_latent_when_v3_and_leaves_off_untouched(
    session: Session, tmp_path: Path
) -> None:
    def _ref_inj(ref: Reference) -> ReferenceInjection:
        return ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=1,
            input_path="project/luca.png",
            reference_id=str(ref.id),
            role="CHARACTER",
            speaker_key="a",
            subject_key="a",
        )

    # 1. Switch ON ("v3"): sliced latent created & loaded into clip2
    _clip1, clip2_on, cand1_on, ref_on, ending_on = _seed_two_clip_episode(session, tmp_path / "on", compiler="v3")
    win = CandidateSpeechWindow(candidate_id=cand1_on.id, speech_in=0.5, speech_out=2.1, words_json=[])
    session.add(win)
    session.flush()
    f_cut, trim_path = ensure_candidate_trim_latent(session, cand1_on, speech_out=2.1)
    assert f_cut == 73 and trim_path is not None and Path(trim_path).is_file()
    session.commit()

    cont_profile = session.query(WorkflowProfile).filter_by(key="cont_p", project_id=clip2_on.episode.project_id).one()
    req_on = CandidateGenerationRequest(
        clip_id=clip2_on.id,
        workflow_profile_id=cont_profile.id,
        seed=42,
        output_prefix="v/clip2",
        latent_prefix="l/clip2",
        references=(_ref_inj(ref_on),),
        video_context=22,
        audio_context=22,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        **valid_contract_kwargs(workflow_role="CONTINUE", previous_ending=ending_on),
    )
    prepared_on = prepare_candidate_generation(
        session, mock_workflow_injector(workflow_mode="CONTINUE", video_context=22, audio_context=22), req_on
    )
    cont_contract = prepared_on.candidate.workflow_snapshot_json["metadata"]["continuity_contract"]
    assert cont_contract["load_latent_path"] == trim_path
    assert cont_contract["trim_continuation"]["trim_cut_frames"] == 73
    assert cont_contract["trim_continuation"]["canonical_latent_path"] == cand1_on.canonical_latent_path

    # 2. Switch OFF ("off"): ensure_candidate_trim_latent no-ops and canonical_latent_path is loaded verbatim
    _clip1_off, clip2_off, cand1_off, ref_off, ending_off = _seed_two_clip_episode(session, tmp_path / "off", compiler="off")
    f_cut_off, trim_off = ensure_candidate_trim_latent(session, cand1_off, speech_out=2.1)
    assert (f_cut_off, trim_off) == (None, None)
    cont_off = session.query(WorkflowProfile).filter_by(key="cont_p", project_id=clip2_off.episode.project_id).one()
    req_off = CandidateGenerationRequest(
        clip_id=clip2_off.id,
        workflow_profile_id=cont_off.id,
        seed=42,
        output_prefix="v/clip2",
        latent_prefix="l/clip2",
        references=(_ref_inj(ref_off),),
        video_context=22,
        audio_context=22,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        **valid_contract_kwargs(workflow_role="CONTINUE", previous_ending=ending_off),
    )
    prepared_off = prepare_candidate_generation(
        session, mock_workflow_injector(workflow_mode="CONTINUE", video_context=22, audio_context=22), req_off
    )
    cont_contract_off = prepared_off.candidate.workflow_snapshot_json["metadata"]["continuity_contract"]
    assert cont_contract_off["load_latent_path"] == cand1_off.canonical_latent_path
    assert cont_contract_off["trim_continuation"] is None


def test_assembly_locks_trim_aware_joins_for_speaker_change_and_same_speaker() -> None:
    def _item(cid: str, speaker: str, speech_in: float, speech_out: float, trim_cont=None):
        item = {
            "candidate_id": cid,
            "duration_sec": 5.875,
            "trim": {"start_sec": round(max(0.0, speech_in - 0.15), 3), "end_sec": round(speech_out + 0.25, 3),
                     "removed_head_sec": round(max(0.0, speech_in - 0.15), 3),
                     "removed_tail_sec": round(5.875 - (speech_out + 0.25), 3)},
            "speech": {"in": speech_in, "out": speech_out, "first": speaker, "last": speaker},
        }
        if trim_cont:
            item["trim_continuation"] = trim_cont
        return item

    # Clip1 (s1) -> [trim F=56] -> Clip2 (s2, speaker change) -> [trim F=73] -> Clip3 (s2, same speaker) -> [legacy] -> Clip4 (s1)
    c1 = _item("c1", "s1", 0.60, 2.10)
    c2 = _item("c2", "s2", 0.90, 2.80, {"active": True, "source_candidate_id": "c1", "trim_cut_frames": 56})
    c3 = _item("c3", "s2", 0.80, 3.10, {"active": True, "source_candidate_id": "c2", "trim_cut_frames": 73})
    c4 = _item("c4", "s1", 0.50, 2.00)

    media = [c1, c2, c3, c4]
    assembly._apply_trim_aware_joins(media)
    assembly._tighten_speaker_changes(media, 0.25)

    # First clip head still trimmed (0.60 - 0.15 = 0.45), tail locked at 56 / 24.0
    assert c1["trim"]["start_sec"] == 0.45
    assert abs(c1["trim"]["end_sec"] - (56 / 24.0)) < 1e-6
    # Second clip head locked at 0.0 (not overwritten by tighten!), tail locked at 73 / 24.0
    assert c2["trim"]["start_sec"] == 0.0
    assert abs(c2["trim"]["end_sec"] - (73 / 24.0)) < 1e-6
    # Third clip head locked at 0.0, tail tightened for speaker change to c4
    assert c3["trim"]["start_sec"] == 0.0
    assert c3["trim"]["end_sec"] < 3.4
    assert c4["trim"]["start_sec"] > 0.0
    # Last clip tail remains speech_out + post
    assert c4["trim"]["end_sec"] == 2.25


def test_alembic_i8j9k0l1m2n3_upgrade_downgrade_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "mig_test.db"
    backend_dir = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("H3_STUDIO_ENVIRONMENT", "test")
    monkeypatch.setenv("H3_STUDIO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("H3_STUDIO_DATABASE_FILENAME", "mig_test.db")
    get_settings.cache_clear()
    try:
        cfg = Config(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "migrations"))

        command.upgrade(cfg, "i8j9k0l1m2n3")
        eng = create_database_engine(type("S", (), {"resolved_database_url": f"sqlite:///{db_path}"})())
        try:
            cols = {c["name"] for c in inspect(eng).get_columns("candidate_speech_windows")}
            assert {"trim_cut_frames", "trim_latent_path"} <= cols
        finally:
            eng.dispose()

        command.downgrade(cfg, "h7i8j9k0l1m2")
        eng = create_database_engine(type("S", (), {"resolved_database_url": f"sqlite:///{db_path}"})())
        try:
            cols = {c["name"] for c in inspect(eng).get_columns("candidate_speech_windows")}
            assert "trim_cut_frames" not in cols and "trim_latent_path" not in cols
        finally:
            eng.dispose()

        command.upgrade(cfg, "i8j9k0l1m2n3")
    finally:
        get_settings.cache_clear()
