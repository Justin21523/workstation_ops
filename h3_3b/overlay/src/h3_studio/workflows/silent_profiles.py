"""Project-owned experimental H3 silent conditioning graph transforms.

The input workflow is always an in-memory API graph clone.  Golden workflow
files and installed ComfyUI nodes are never modified.
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Any


def _next_node_id(api: dict[str, dict[str, Any]]) -> str:
    return str(max((int(key) for key in api if str(key).isdigit()), default=0) + 1)


def apply_video_only_context(
    api: dict[str, dict[str, Any]],
    *,
    motion_context_node_id: str,
    load_latent_node_id: str,
    previous_video_path: str,
    context_frames: int,
) -> dict[str, Any]:
    """Replace latent AV context with frames from the approved raw video."""

    if not previous_video_path:
        raise ValueError("SILENT_VIDEO_ONLY_CONTEXT requires previous approved video")
    motion = api.get(str(motion_context_node_id))
    if not isinstance(motion, dict):
        raise ValueError("SILENT_VIDEO_ONLY_CONTEXT motion context node is missing")
    inputs = motion.setdefault("inputs", {})
    inputs.pop("context_latent", None)
    inputs.pop("context_audio", None)
    load_latent = api.pop(str(load_latent_node_id), None)
    if load_latent is not None and not isinstance(load_latent, dict):
        raise ValueError("invalid latent loader node")
    load_id = _next_node_id(api)
    components_id = str(int(load_id) + 1)
    # ComfyUI's native LoadVideo node exposes a COMBO of filenames already
    # present in its flat input directory -- it does not accept an
    # arbitrary path, and has no "upload" input. The caller is responsible
    # for staging previous_video_path into that directory beforehand; only
    # the bare filename is wired here.
    api[load_id] = {
        "class_type": "LoadVideo",
        "inputs": {"file": Path(previous_video_path).name},
    }
    api[components_id] = {
        "class_type": "GetVideoComponents",
        "inputs": {"video": [load_id, 0]},
    }
    inputs["context_frames"] = [components_id, 0]
    return {
        "profile": "SILENT_VIDEO_ONLY_CONTEXT",
        "context_frames": context_frames,
        "context_source": "APPROVED_RAW_VIDEO",
        "context_video_path": previous_video_path,
        "context_video_sha256": sha256(Path(previous_video_path).read_bytes()).hexdigest(),
        "context_latent_connected": False,
        "context_audio_connected": False,
        "load_video_node": load_id,
        "components_node": components_id,
    }


def apply_encoded_silence_audio_anchor(
    api: dict[str, dict[str, Any]],
    *,
    conditioning_node_id: str,
    latent_node_id: str,
    basic_guider_node_id: str,
    audio_vae_node_id: str,
    silence_audio_path: str,
    frame_idx: int = 0,
) -> dict[str, Any]:
    """Attach stock MiniMaxH3AddGuide with a staged silence WAV."""

    if not silence_audio_path:
        raise ValueError("encoded silence profile requires a silence audio path")
    for node_id in (conditioning_node_id, latent_node_id, basic_guider_node_id, audio_vae_node_id):
        if str(node_id) not in api:
            raise ValueError(f"encoded silence guide node is missing: {node_id}")
    load_id = _next_node_id(api)
    guide_id = str(int(load_id) + 1)
    api[load_id] = {
        "class_type": "LoadAudio",
        "inputs": {"audio": silence_audio_path},
    }
    api[guide_id] = {
        "class_type": "MiniMaxH3AddGuide",
        "inputs": {
            "positive": [str(conditioning_node_id), 0],
            "latent": [str(latent_node_id), 1],
            "audio_vae": [str(audio_vae_node_id), 0],
            "audio": [load_id, 0],
            "frame_idx": int(frame_idx),
        },
    }
    guider = api[str(basic_guider_node_id)]
    guider.setdefault("inputs", {})["conditioning"] = [guide_id, 0]
    return {
        "profile": "SILENT_ENCODED_AUDIO_ANCHOR",
        "silence_audio_path": silence_audio_path,
        "silence_audio_sha256": sha256(Path(silence_audio_path).read_bytes()).hexdigest(),
        "audio_vae_node": str(audio_vae_node_id),
        "guide_node": guide_id,
        "audio_loader_node": load_id,
        "frame_idx": frame_idx,
    }


__all__ = ["apply_encoded_silence_audio_anchor", "apply_video_only_context"]
