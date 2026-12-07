"""Trim-aware AV latent slicing for H3 continuation on the 17g + 5 pixel / 5g + 2 video-latent grid."""

from __future__ import annotations

import json
import math
import struct
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings, resolve_project_storage_root
from h3_studio.db.models import Candidate, CandidateSpeechWindow, EpisodePromptSetting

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


def compute_trim_cut(
    speech_out: float,
    total_video_steps: int,
    *,
    fps: int = FPS,
    pad_sec: float = TRIM_TAIL_PAD_SEC,
) -> tuple[int, int, int]:
    """Compute (F_cut, T_v, T_a) on H3's 17g+5 frame grid covering speech_out + pad_sec."""
    if total_video_steps < LATENT_BASE + LATENT_STEP or (total_video_steps - LATENT_BASE) % LATENT_STEP != 0:
        raise ValueError(f"unsupported video latent length {total_video_steps}; expected 5g+2 >= 7")
    g_max = (total_video_steps - LATENT_BASE) // LATENT_STEP
    actual_frames = GRID_STEP * g_max + GRID_BASE
    total_sec = actual_frames / float(fps)
    target_sec = max(MIN_GRID_FRAMES / float(fps), min(float(speech_out) + pad_sec, total_sec))
    target_frames = round(target_sec * fps)
    if target_frames <= MIN_GRID_FRAMES:
        g = 1
    else:
        g = min(math.ceil((target_frames - GRID_BASE) / float(GRID_STEP)), g_max)
    f_cut = GRID_STEP * g + GRID_BASE
    t_v = LATENT_STEP * g + LATENT_BASE
    t_a = int(round(f_cut * AUDIO_RESCALE))
    return f_cut, t_v, t_a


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
) -> tuple[int, Path | None]:
    """Slice AV latent up to the smallest 17g+5 grid >= round((speech_out + 0.25) * 24).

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

    f_cut, t_v, t_a = compute_trim_cut(speech_out, total_v)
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
    output_dir: Path | None = None
    if settings is not None and settings.environment != "test":
        project_settings = candidate.clip.episode.project.settings_json if candidate.clip.episode else None
        canonical_root = resolve_project_storage_root(
            settings, project_settings, key="canonical_latent_root", default=settings.resolved_canonical_latent_root
        )
        output_dir = canonical_root / "trims" / f"ep_{candidate.clip.episode_id.hex}"
    elif settings is not None and src.is_relative_to(settings.resolved_project_root):
        output_dir = settings.resolved_canonical_latent_root / "trims" / f"ep_{candidate.clip.episode_id.hex}"
    f_cut, dest = slice_av_latent(
        src, speech_out=speech_out, output_dir=output_dir, candidate_tag=f"cand_{candidate.id.hex}"
    )
    win = session.get(CandidateSpeechWindow, candidate.id)
    if win is not None:
        win.trim_cut_frames = f_cut
        win.trim_latent_path = str(dest) if dest is not None else None
    return f_cut, (str(dest) if dest is not None else None)
