"""Reconcile installed H3 node limits with validated profile capabilities."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from h3_studio.workflows.manifest import SemanticManifest


class CapabilityReconciliationError(ValueError):
    """Raised when an object_info payload cannot describe the installed H3 node."""


@dataclass(frozen=True, slots=True)
class H3NodeCapability:
    picture_slots: int
    video_slots: int
    paired_video_audio_slots: int
    audio_slots: int
    ref_image_size_options: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ReconciledWorkflowCapability:
    profile_key: str
    picture_slots: int
    video_slots: int
    audio_slots: int
    paired_video_audio_slots: int
    paired_video_audio_state: str
    ref_image_size_state: str
    ref_image_size_options: tuple[str, ...]


def parse_h3_object_info(payload: dict[str, Any]) -> H3NodeCapability:
    try:
        node = payload["MiniMaxH3ReferenceToVideo"]
        optional = node["input"]["optional"]
        required = node["input"]["required"]
        picture = _autogrow_max(optional, "ref_images", "ref_image")
        video = _autogrow_max(optional, "ref_videos", "ref_video")
        paired = _autogrow_max(optional, "ref_video_audios", "ref_video_audio")
        audio = _autogrow_max(optional, "ref_audios", "ref_audio")
        options = tuple(str(value) for value in required["ref_image_size"][1]["options"])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise CapabilityReconciliationError(
            "MiniMaxH3ReferenceToVideo object_info is invalid"
        ) from exc
    return H3NodeCapability(
        picture_slots=picture,
        video_slots=video,
        paired_video_audio_slots=paired,
        audio_slots=audio,
        ref_image_size_options=options,
    )


def reconcile_manifest_capability(
    manifest: SemanticManifest, installed: H3NodeCapability
) -> ReconciledWorkflowCapability:
    """Return only the safe intersection; node maxima never promote support."""

    supported_ref_size = next(
        (control for control in manifest.controls if control.key == "ref_image_size"),
        None,
    )
    ref_size_supported = (
        supported_ref_size is not None
        and supported_ref_size.state == "SUPPORTED"
        and set(supported_ref_size.options).issubset(installed.ref_image_size_options)
    )
    declared_paired = manifest.capabilities.paired_video_audio_slots
    return ReconciledWorkflowCapability(
        profile_key=manifest.profile_key,
        picture_slots=min(manifest.capabilities.picture_slots, installed.picture_slots),
        video_slots=min(manifest.capabilities.video_slots, installed.video_slots),
        audio_slots=min(manifest.capabilities.audio_slots, installed.audio_slots),
        paired_video_audio_slots=min(declared_paired, installed.paired_video_audio_slots),
        paired_video_audio_state=(
            "SUPPORTED"
            if declared_paired > 0 and declared_paired <= installed.paired_video_audio_slots
            else "PARTIAL"
            if installed.paired_video_audio_slots > 0
            else "UNSUPPORTED"
        ),
        ref_image_size_state="SUPPORTED" if ref_size_supported else "PARTIAL",
        ref_image_size_options=(
            tuple(
                option
                for option in supported_ref_size.options
                if option in installed.ref_image_size_options
            )
            if supported_ref_size is not None
            else ()
        ),
    )


def _autogrow_max(optional: dict[str, Any], family: str, input_name: str) -> int:
    definition = optional[family]
    if not isinstance(definition, list) or len(definition) < 2:
        raise ValueError(f"{family} must be an auto-grow definition")
    configuration = definition[1]
    if not isinstance(configuration, dict):
        raise ValueError(f"{family} auto-grow configuration is invalid")
    # ComfyUI publishes an auto-grow family's maximum at the configuration
    # level.  Older diagnostic fixtures sometimes put it on the child input;
    # retain that form solely for backwards-compatible offline inspection.
    if "max" in configuration:
        return int(configuration["max"])
    template = configuration["template"]
    required = template["input"]["required"]
    return int(required[input_name][1]["max"])
