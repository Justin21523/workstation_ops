"""Trim-aware AV latent slicing for H3 continuation on the 17g + 5 pixel / 5g + 2 video-latent grid."""

from __future__ import annotations

import json
import logging
import math
import subprocess
import struct
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings, resolve_project_storage_root
from h3_studio.db.models import Candidate, CandidateSpeechWindow, EpisodePromptSetting

logger = logging.getLogger(__name__)

FPS = 24
GRID_BASE = 5
GRID_STEP = 17
LATENT_BASE = 2
LATENT_STEP = 5
MIN_GRID_FRAMES = 22
AUDIO_RESCALE = 5.0 / 3.0
TRIM_TAIL_PAD_SEC = 0.25

_DTYPE_BYTES = {
    "BOOL": 1, "U8": 1, "I8": 1, "F8_E4M3": 1, "F8_E5M2": 1,
    "I16": 2, "U16": 2, "F16": 2, "BF16": 2,
    "I32": 4, "U32": 4, "F32": 4,
    "I64": 8, "U64": 8, "F64": 8,
}


def read_latent_video_frames(path: Path) -> int | None:
    """Return latent pixel-equivalent frame count 17*((T-2)//5)+5 from a safetensors header."""
    try:
        header, _ = _read_safetensors_header(path)
        v_info = header.get("video")
        if not isinstance(v_info, dict):
            return None
        v_shape = [int(x) for x in v_info.get("shape", [])]
        if len(v_shape) == 5:
            total_v = v_shape[2]
        elif len(v_shape) == 4:
            total_v = v_shape[1]
        else:
            return None
        if total_v < LATENT_BASE + LATENT_STEP or (total_v - LATENT_BASE) % LATENT_STEP != 0:
            return None
        return GRID_STEP * ((total_v - LATENT_BASE) // LATENT_STEP) + GRID_BASE
    except Exception:
        return None


def probe_mp4_frames(path: Path) -> int | None:
    """Probe decoded/stream frame count from an MP4 file; returns None when missing or non-media."""
    if not path.is_file():
        return None
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                "-show_entries", "stream=nb_read_frames,nb_frames", "-of", "json", str(path),
            ],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=15,
        )
        streams = json.loads(out).get("streams") or []
        if not streams:
            return None
        raw = streams[0].get("nb_read_frames") or streams[0].get("nb_frames")
        if raw is not None and str(raw).isdigit() and int(raw) > 0:
            return int(raw)
        return None
    except Exception:
        return None


def compute_trim_cut_coords(
    speech_out: float,
    total_video_steps: int,
    *,
    fps: int = FPS,
    pad_sec: float = TRIM_TAIL_PAD_SEC,
    source_context_frames: int = 0,
) -> tuple[int, int, int, int]:
    """Compute (F_cut_latent, F_cut_mp4, T_v, T_a) aligning latent trim tail to MP4 frame coordinates."""
    if total_video_steps < LATENT_BASE + LATENT_STEP or (total_video_steps - LATENT_BASE) % LATENT_STEP != 0:
        raise ValueError(f"unsupported video latent length {total_video_steps}; expected 5g+2 >= 7")
    if source_context_frames < 0:
        raise ValueError(f"source_context_frames cannot be negative: {source_context_frames}")
    g_max = (total_video_steps - LATENT_BASE) // LATENT_STEP
    actual_latent_frames = GRID_STEP * g_max + GRID_BASE
    if source_context_frames >= actual_latent_frames:
        raise ValueError(
            f"source_context_frames={source_context_frames} >= total latent frames={actual_latent_frames}"
        )
    target_mp4_frame = max(1, math.ceil((float(speech_out) + pad_sec) * float(fps) - 1e-9))
    target_latent_frame = min(target_mp4_frame + source_context_frames, actual_latent_frames)
    target_latent_frame = max(MIN_GRID_FRAMES, target_latent_frame)
    if target_latent_frame <= MIN_GRID_FRAMES:
        g = 1
    else:
        g = min(math.ceil((target_latent_frame - GRID_BASE) / float(GRID_STEP)), g_max)
    f_cut_latent = GRID_STEP * g + GRID_BASE
    if f_cut_latent <= source_context_frames:
        g = min(g_max, max(1, math.ceil((source_context_frames + 1 - GRID_BASE) / float(GRID_STEP))))
        f_cut_latent = GRID_STEP * g + GRID_BASE
    f_cut_mp4 = max(1, f_cut_latent - source_context_frames)
    t_v = LATENT_STEP * g + LATENT_BASE
    t_a = int(round(f_cut_latent * AUDIO_RESCALE))
    return f_cut_latent, f_cut_mp4, t_v, t_a


def compute_trim_cut(
    speech_out: float,
    total_video_steps: int,
    *,
    fps: int = FPS,
    pad_sec: float = TRIM_TAIL_PAD_SEC,
    source_context_frames: int = 0,
) -> tuple[int, int, int]:
    """Compute (F_cut_latent, T_v, T_a) on H3's 17g+5 frame grid covering speech_out + pad_sec + ctx."""
    f_cut_latent, _f_cut_mp4, t_v, t_a = compute_trim_cut_coords(
        speech_out,
        total_video_steps,
        fps=fps,
        pad_sec=pad_sec,
        source_context_frames=source_context_frames,
    )
    return f_cut_latent, t_v, t_a


def _read_safetensors_header(path: Path) -> tuple[dict[str, Any], int]:
    with path.open("rb") as f:
        hdr_len_bytes = f.read(8)
        if len(hdr_len_bytes) != 8:
            raise ValueError(f"{path} is truncated (<8 bytes)")
        (hdr_len,) = struct.unpack("<Q", hdr_len_bytes)
        hdr_bytes = f.read(hdr_len)
        if len(hdr_bytes) != hdr_len:
            raise ValueError(f"{path} header truncated")
        header = json.loads(hdr_bytes.decode("utf-8"))
        if not isinstance(header, dict):
            raise ValueError(f"{path} header is not a JSON object")
        return header, 8 + hdr_len


def _slice_axis_bytes(raw: bytes, shape: list[int], dtype: str, axis: int, limit: int) -> tuple[list[int], bytes]:
    """Slice contiguous row-major tensor bytes along ``axis`` as [:limit]."""
    elem = _DTYPE_BYTES.get(dtype)
    if elem is None:
        raise ValueError(f"unsupported safetensors dtype: {dtype}")
    expected_len = math.prod(shape) * elem
    if len(raw) != expected_len:
        raise ValueError(f"tensor byte size {len(raw)} != expected {expected_len} for {shape} {dtype}")
    outer = math.prod(shape[:axis]) if axis > 0 else 1
    inner = math.prod(shape[axis + 1:]) if axis + 1 < len(shape) else 1
    row_stride = shape[axis] * inner * elem
    keep_bytes = limit * inner * elem
    out = bytearray(outer * keep_bytes)
    for i in range(outer):
        src_off = i * row_stride
        dst_off = i * keep_bytes
        out[dst_off:dst_off + keep_bytes] = raw[src_off:src_off + keep_bytes]
    new_shape = list(shape)
    new_shape[axis] = limit
    return new_shape, bytes(out)


def slice_av_latent(
    source_latent: Path,
    *,
    speech_out: float,
    output_dir: Path | None = None,
    candidate_tag: str | None = None,
    source_context_frames: int = 0,
) -> tuple[int, Path | None]:
    """Slice AV latent up to the smallest 17g+5 grid covering ceil((speech_out + 0.25)*24) + ctx.

    Never overwrites ``source_latent``. When ``T_v`` equals the full latent length, returns
    ``(f_cut, None)`` so callers reuse the canonical latent directly without redundant copies.
    """
    header, data_base = _read_safetensors_header(source_latent)
    if "video" not in header or "audio" not in header:
        raise ValueError(f"{source_latent} is missing video/audio tensors")

    v_info = header["video"]
    a_info = header["audio"]
    v_shape = [int(x) for x in v_info["shape"]]
    a_shape = [int(x) for x in a_info["shape"]]
    if len(v_shape) == 5:
        v_axis, total_v = 2, v_shape[2]
    elif len(v_shape) == 4:
        v_axis, total_v = 1, v_shape[1]
    else:
        raise ValueError(f"unexpected video latent shape={v_shape}")
    if len(a_shape) not in (3, 4):
        raise ValueError(f"unexpected audio latent shape={a_shape}")
    a_axis, total_a = len(a_shape) - 1, a_shape[-1]

    f_cut, f_cut_mp4, t_v, t_a = compute_trim_cut_coords(
        speech_out, total_v, source_context_frames=source_context_frames
    )
    if t_v >= total_v:
        return f_cut, None
    t_a = min(t_a, total_a)
    overhang = t_a - AUDIO_RESCALE * f_cut
    if not (-0.5 < overhang < 0.5):
        raise ValueError(f"audio step {t_a} out of valid overhang for {f_cut} frames")

    tensors: dict[str, tuple[str, list[int], bytes]] = {}
    with source_latent.open("rb") as f:
        for key, info in header.items():
            if key == "__metadata__":
                continue
            s, e = int(info["data_offsets"][0]), int(info["data_offsets"][1])
            f.seek(data_base + s)
            raw = f.read(e - s)
            dtype = str(info["dtype"])
            shape = [int(x) for x in info["shape"]]
            if key == "video":
                shape, raw = _slice_axis_bytes(raw, shape, dtype, v_axis, t_v)
            elif key == "audio":
                shape, raw = _slice_axis_bytes(raw, shape, dtype, a_axis, t_a)
            tensors[key] = (dtype, shape, raw)

    meta = dict(header.get("__metadata__") or {})
    meta["trim_cut_frames"] = str(f_cut)
    meta["source_context_frames"] = str(source_context_frames)
    meta["trim_cut_mp4_frames"] = str(f_cut_mp4)
    meta["trim_source_name"] = source_latent.name

    new_header: dict[str, Any] = {"__metadata__": meta}
    offset = 0
    payload_parts: list[bytes] = []
    for key, (dtype, shape, raw) in tensors.items():
        end = offset + len(raw)
        new_header[key] = {"dtype": dtype, "shape": shape, "data_offsets": [offset, end]}
        payload_parts.append(raw)
        offset = end

    hdr_bytes = json.dumps(new_header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    pad = (-len(hdr_bytes)) % 8
    if pad:
        hdr_bytes += b" " * pad

    dest_dir = output_dir or (source_latent.parent / "trims")
    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = candidate_tag or source_latent.stem
    dest = dest_dir / f"{stem}_trim_f{f_cut}.safetensors"
    if dest.resolve() == source_latent.resolve():
        raise ValueError("derived trim latent path cannot equal source path")
    tmp = dest_dir / f".{dest.name}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with tmp.open("wb") as out:
            out.write(struct.pack("<Q", len(hdr_bytes)))
            out.write(hdr_bytes)
            for part in payload_parts:
                out.write(part)
        tmp.replace(dest)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return f_cut, dest


def _resolve_candidate_latent_file(candidate: Candidate, settings: AppSettings | None) -> Path | None:
    project_settings = candidate.clip.episode.project.settings_json if candidate.clip and candidate.clip.episode else None
    candidates: list[Path] = []
    if candidate.canonical_latent_path:
        raw = Path(candidate.canonical_latent_path.strip())
        candidates.append(raw)
        if not raw.is_absolute() and settings is not None:
            root = resolve_project_storage_root(settings, project_settings, key="canonical_latent_root",
                                                default=settings.resolved_canonical_latent_root)
            candidates.append(root / raw)
    if candidate.latent_path:
        raw = Path(candidate.latent_path.strip())
        candidates.append(raw)
        if not raw.is_absolute() and settings is not None:
            candidates.append(settings.resolved_comfyui_output_root / raw)
    return next((p for p in candidates if p.is_file()), None)


def _resolve_candidate_video_file(candidate: Candidate, settings: AppSettings | None) -> Path | None:
    project_settings = candidate.clip.episode.project.settings_json if candidate.clip and candidate.clip.episode else None
    candidates: list[Path] = []
    if candidate.canonical_video_path:
        raw = Path(candidate.canonical_video_path.strip())
        candidates.append(raw)
        if not raw.is_absolute() and settings is not None:
            root = resolve_project_storage_root(settings, project_settings, key="canonical_video_root",
                                                default=settings.resolved_canonical_video_root)
            candidates.append(root / raw)
    if candidate.video_path:
        raw = Path(candidate.video_path.strip())
        candidates.append(raw)
        if not raw.is_absolute() and settings is not None:
            candidates.append(settings.resolved_comfyui_output_root / raw)
    return next((p for p in candidates if p.is_file()), None)


def resolve_candidate_source_context_frames(
    candidate: Candidate,
    *,
    settings: AppSettings | None = None,
    latent_frames: int | None = None,
) -> tuple[int, int | None]:
    """Determine leading context frames C in candidate's latent and cross-validate against MP4."""
    wf_meta = (candidate.workflow_snapshot_json or {}).get("metadata") or {}
    wf_mode = str(wf_meta.get("workflow_mode") or "").upper()
    if wf_mode == "START":
        declared = 0
    elif candidate.video_context is not None:
        declared = int(candidate.video_context)
    elif isinstance(wf_meta.get("continuity_contract"), dict) and wf_meta["continuity_contract"].get("video_context") is not None:
        declared = int(wf_meta["continuity_contract"]["video_context"])
    else:
        declared = 0

    video_path = _resolve_candidate_video_file(candidate, settings)
    mp4_frames = probe_mp4_frames(video_path) if video_path is not None else None
    if latent_frames is not None and mp4_frames is not None and mp4_frames > 0:
        observed = latent_frames - mp4_frames
        if observed >= 0:
            if observed != declared:
                logger.warning(
                    "candidate %s source context mismatch: declared=%s observed(latent-mp4)=%s (%s-%s); using observed",
                    candidate.id, declared, observed, latent_frames, mp4_frames,
                )
            return observed, mp4_frames
    return declared, mp4_frames


def ensure_candidate_trim_latent(
    session: Session,
    candidate: Candidate,
    *,
    speech_out: float,
    settings: AppSettings | None = None,
) -> tuple[int | None, str | None]:
    """Slice and record trim continuation metadata when the Episode runs prompt_compiler=='v3'."""
    setting = session.get(EpisodePromptSetting, candidate.clip.episode_id)
    if setting is None or setting.prompt_compiler != "v3":
        return None, None
    if not bool((setting.options_json or {}).get("trim_continuation", True)):
        return None, None
    src = _resolve_candidate_latent_file(candidate, settings)
    if src is None:
        return None, None
    latent_frames = read_latent_video_frames(src)
    source_context_frames, mp4_frames = resolve_candidate_source_context_frames(
        candidate, settings=settings, latent_frames=latent_frames
    )
    output_dir: Path | None = None
    if settings is not None and settings.environment != "test":
        project_settings = candidate.clip.episode.project.settings_json if candidate.clip and candidate.clip.episode else None
        canonical_root = resolve_project_storage_root(
            settings, project_settings, key="canonical_latent_root", default=settings.resolved_canonical_latent_root
        )
        output_dir = canonical_root / "trims" / f"ep_{candidate.clip.episode_id.hex}"
    elif settings is not None and src.is_relative_to(settings.resolved_project_root):
        output_dir = settings.resolved_canonical_latent_root / "trims" / f"ep_{candidate.clip.episode_id.hex}"
    f_cut, dest = slice_av_latent(
        src,
        speech_out=speech_out,
        output_dir=output_dir,
        candidate_tag=f"cand_{candidate.id.hex}",
        source_context_frames=source_context_frames,
    )
    f_cut_mp4 = max(1, f_cut - source_context_frames)
    win = session.get(CandidateSpeechWindow, candidate.id)
    if win is not None:
        win.trim_cut_frames = f_cut
        win.trim_latent_path = str(dest) if dest is not None else None
    out_meta = dict(candidate.output_metadata_json or {})
    out_meta["trim_metadata"] = {
        "trim_cut_frames": int(f_cut),
        "source_context_frames": int(source_context_frames),
        "trim_cut_mp4_frames": int(f_cut_mp4),
        "latent_frames": latent_frames,
        "mp4_frames": mp4_frames,
    }
    candidate.output_metadata_json = out_meta
    return f_cut, (str(dest) if dest is not None else None)
