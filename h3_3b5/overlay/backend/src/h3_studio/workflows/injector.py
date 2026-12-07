# backend/src/h3_studio/workflows/injector.py
from __future__ import annotations

import re

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from h3_studio.domain.enums import ReferenceSlotKind, SceneTransitionMode, WorkflowMode
from h3_studio.workflows.converter import ui_workflow_to_api
from h3_studio.workflows.errors import WorkflowInjectionError
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import (
    ManifestRegistry,
    SemanticManifest,
    validate_manifest_against_workflow,
)


class ReferenceInjection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    slot_kind: ReferenceSlotKind
    slot_index: int = Field(ge=1)
    input_path: str = Field(min_length=1)
    # Optional authority metadata is populated by the ReferencePreset
    # resolver. Direct callers may omit it, but production preset references
    # must carry it so inactive character voices are not mistaken for
    # unbound audio.
    reference_id: str | None = None
    reference_version: int | None = None
    checksum: str | None = None
    role: str | None = None
    subject_id: str | None = None
    subject_key: str | None = None
    entity_id: str | None = None
    entity_key: str | None = None
    speaker_id: str | None = None
    speaker_key: str | None = None
    is_primary_voice: bool = False
    is_auxiliary: bool = False

    @model_validator(mode="after")
    def validate_input_path(self) -> ReferenceInjection:
        path = PurePosixPath(self.input_path)
        if path.is_absolute() or ".." in path.parts or "\\" in self.input_path:
            raise ValueError("reference input path must be safe and relative to ComfyUI input")
        return self


class WorkflowInjectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    profile_key: str
    clip_index: int = Field(ge=1)
    prompt: str = Field(min_length=1)
    seed: int = Field(ge=0, le=2**63 - 1)
    output_prefix: str = Field(min_length=1)
    latent_prefix: str = Field(min_length=1)
    references: tuple[ReferenceInjection, ...]
    previous_canonical_latent: Path | None = None
    previous_canonical_video: Path | None = None
    previous_clip_index: int | None = Field(default=None, ge=1)
    video_context: int | None = Field(default=None, ge=0)
    audio_context: int | None = Field(default=None, ge=0)
    active_speaker_keys: tuple[str, ...] = ()
    silent_context_profile: str | None = None
    silence_audio_path: str | None = None
    ref_image_size: Literal["match", "max"] | None = None
    scene_transition_mode: SceneTransitionMode | None = None
    clip_frames: int | None = Field(default=None, ge=5)
    allow_no_references: bool = False  # r5-v3.1 empty scenes (people_policy=empty)

    @model_validator(mode="after")
    def validate_text_and_paths(self) -> WorkflowInjectionRequest:
        if not self.prompt.strip():
            raise ValueError("prompt must not be blank")
        _safe_relative_prefix(self.output_prefix, "output_prefix")
        _safe_relative_prefix(self.latent_prefix, "latent_prefix")
        keys = [(item.slot_kind, item.slot_index) for item in self.references]
        if len(keys) != len(set(keys)):
            raise ValueError("reference slots must be unique")
        return self


@dataclass(frozen=True, slots=True)
class InjectedWorkflow:
    prompt: dict[str, dict[str, Any]]
    metadata: dict[str, Any]


class WorkflowInjector:
    def __init__(self, loader: WorkflowTemplateLoader, registry: ManifestRegistry) -> None:
        self.loader = loader
        self.registry = registry

    def build(self, request: WorkflowInjectionRequest) -> InjectedWorkflow:
        manifest = self.registry.get(request.profile_key)
        loaded = self.loader.load(manifest.template_filename)
        validate_manifest_against_workflow(manifest, loaded)
        self._validate_request(request, manifest)
        api = ui_workflow_to_api(loaded.clone_document())

        self._set(api, manifest, "prompt", "value", request.prompt.strip())
        if request.clip_frames is not None:
            if (request.clip_frames - 5) % 17 or "clip_duration" not in manifest.nodes:
                raise WorkflowInjectionError("clip length override requires a 17k+5 value and a clip_duration node")
            self._set(api, manifest, "clip_duration", "value", request.clip_frames / 24)
        self._set(api, manifest, "seed", "noise_seed", request.seed)
        self._set(api, manifest, "save_video", "filename_prefix", request.output_prefix)
        self._set(api, manifest, "save_latent", "filename_prefix", request.latent_prefix)
        self._set(api, manifest, "save_latent", "clip_index", request.clip_index)

        # ``0`` is a meaningful runtime value in the upstream node (it
        # follows the video span), so never use truthiness for context
        # overrides.  F10 does not use 0 as a silent profile, but preserving
        # the value here prevents an evidence/projection mismatch.
        video_context = (
            request.video_context
            if request.video_context is not None
            else manifest.defaults.video_context
        )
        audio_context = (
            request.audio_context
            if request.audio_context is not None
            else manifest.defaults.audio_context
        )
        ref_image_size = request.ref_image_size or manifest.defaults.ref_image_size
        h3_class = api[str(manifest.nodes["h3_reference"].node_id)].get("class_type")
        if h3_class != "MiniMaxH3ImageToVideo":
            self._set(api, manifest, "h3_reference", "ref_image_size", ref_image_size)
        if manifest.workflow_mode is WorkflowMode.CONTINUE:
            assert request.previous_clip_index is not None
            if request.silent_context_profile != "SILENT_VIDEO_ONLY_CONTEXT":
                assert request.previous_canonical_latent is not None
                self._set(
                    api, manifest, "load_latent", "latent_path", str(request.previous_canonical_latent)
                )
            self._set(api, manifest, "load_latent", "clip_index", request.previous_clip_index)

            if video_context is None or audio_context is None:
                raise WorkflowInjectionError("CONTINUE context values are required")

            # MiniMaxH3MotionContext.context_length is a ComfyUI COMBO.
            # The workflow stores COMBO values as strings ("22", "39",
            # etc.), while H3 Studio keeps context values numerically in
            # its domain model. Serialize only the runtime COMBO input.
            self._set(
                api,
                manifest,
                "motion_context",
                "context_length",
                str(video_context),
            )
            self._set(
                api,
                manifest,
                "audio_context",
                "value",
                audio_context,
            )

        self._inject_references(api, manifest, request.references)
        profile_evidence: dict[str, Any] | None = None
        if request.silent_context_profile:
            if request.active_speaker_keys:
                raise WorkflowInjectionError(
                    "silent context profiles cannot be used with active speech"
                )
            from h3_studio.workflows.silent_profiles import (
                apply_encoded_silence_audio_anchor,
                apply_video_only_context,
            )

            if request.silent_context_profile == "SILENT_VIDEO_ONLY_CONTEXT":
                if request.previous_canonical_video is None:
                    raise WorkflowInjectionError(
                        "SILENT_VIDEO_ONLY_CONTEXT requires previous canonical video"
                    )
                profile_evidence = apply_video_only_context(
                    api,
                    motion_context_node_id=str(manifest.nodes["motion_context"].node_id),
                    load_latent_node_id=str(manifest.nodes["load_latent"].node_id),
                    previous_video_path=str(request.previous_canonical_video),
                    context_frames=int(video_context or 22),
                )
            elif request.silent_context_profile == "SILENT_ENCODED_AUDIO_ANCHOR":
                if not request.silence_audio_path:
                    raise WorkflowInjectionError(
                        "SILENT_ENCODED_AUDIO_ANCHOR requires silence audio"
                    )
                guider_node_id = next(
                    (
                        node_id
                        for node_id, node in api.items()
                        if isinstance(node, dict) and node.get("class_type") == "BasicGuider"
                    ),
                    None,
                )
                if guider_node_id is None:
                    raise WorkflowInjectionError("encoded silence guide requires BasicGuider")
                profile_evidence = apply_encoded_silence_audio_anchor(
                    api,
                    conditioning_node_id=str(manifest.nodes["motion_context"].node_id),
                    latent_node_id=str(manifest.nodes["h3_reference"].node_id),
                    basic_guider_node_id=str(guider_node_id),
                    audio_vae_node_id=str(manifest.nodes["audio_vae"].node_id),
                    silence_audio_path=request.silence_audio_path,
                )
            else:
                raise WorkflowInjectionError(
                    f"unknown silent context profile: {request.silent_context_profile}"
                )
        self._validate_final(api, manifest, request, video_context, audio_context)
        # H3 resolves every reference family (<Subject N> pictures, <Audio N>,
        # <Video N>) by the compact order of the populated input fields, not
        # by the raw stable slot number -- see the identical rule enforced in
        # _inject_references below. Rank each kind's slot_index ascending so
        # the compaction is deterministic regardless of request.references'
        # insertion order, while preserving that insertion order in the
        # emitted metadata list for readability/backward compatibility.
        rank_by_kind = _compact_index_ranks(request.references)
        references_metadata: list[dict[str, Any]] = []
        for ref in request.references:
            effective_index = rank_by_kind[(ref.slot_kind, ref.slot_index)]
            references_metadata.append(
                {
                    "kind": ref.slot_kind.value,
                    "slot": ref.slot_index,
                    "effective_slot": effective_index,
                    "path": ref.input_path,
                }
            )
        comfyui_effective_input = self._verify_effective_input(api, manifest, request)
        metadata = {
            "profile_key": manifest.profile_key,
            "manifest_version": manifest.manifest_version,
            "workflow_mode": manifest.workflow_mode.value,
            "template_sha256": loaded.sha256,
            "output_nodes": {
                "video": str(manifest.nodes["save_video"].node_id),
                "latent": str(manifest.nodes["save_latent"].node_id),
            },
            "clip_index": request.clip_index,
            "previous_clip_index": request.previous_clip_index,
            "scene_transition_mode": (
                request.scene_transition_mode.value
                if request.scene_transition_mode is not None
                else None
            ),
            "video_context": video_context,
            "audio_context": audio_context,
            "active_speaker_keys": list(request.active_speaker_keys),
            "active_audio_reference_slots": [
                ref.slot_index
                for ref in request.references
                if ref.slot_kind is ReferenceSlotKind.AUDIO
            ],
            "silent_context_profile": request.silent_context_profile,
            "silent_profile_evidence": profile_evidence,
            "ref_image_size": ref_image_size,
            "references": references_metadata,
            "comfyui_effective_input": comfyui_effective_input,
        }
        return InjectedWorkflow(prompt=api, metadata=metadata)

    @staticmethod
    def _verify_effective_input(
        api: dict[str, dict[str, Any]],
        manifest: SemanticManifest,
        request: WorkflowInjectionRequest,
    ) -> dict[str, Any]:
        """Re-read the exact prompt text and reference paths from the api
        graph that is about to be submitted, and prove they match what was
        requested -- never submit a mismatched prompt (F12 Section 28-29).

        This reads back the same ``api`` dict just built above, so it proves
        the injector's own transformation (compaction, node wiring, staging)
        did not silently diverge from its input, not merely that two copies
        of the same string are equal.
        """
        prompt_node_id = str(manifest.nodes["prompt"].node_id)
        extracted_prompt = str(api[prompt_node_id]["inputs"].get("value", ""))
        expected_prompt = request.prompt.strip()
        prompt_matches = extracted_prompt == expected_prompt

        h3_inputs = api[str(manifest.nodes["h3_reference"].node_id)]["inputs"]
        extracted_refs: list[dict[str, Any]] = []
        for input_key, link in h3_inputs.items():
            if not ((input_key.startswith("ref_") or input_key == "first_frame") and isinstance(link, list) and len(link) == 2):
                continue
            source_node = api.get(str(link[0]))
            if source_node is None:
                continue
            source_inputs = source_node.get("inputs", {})
            # A VIDEO reference is wired through a GetVideoComponents adapter
            # node (see _inject_references above) -- one more hop to the
            # actual loader node holding the staged file path.
            video_link = source_inputs.get("video")
            if isinstance(video_link, list) and len(video_link) == 2:
                loader_node = api.get(str(video_link[0])) or {}
                source_inputs = loader_node.get("inputs", {})
            path = (
                source_inputs.get("image")
                or source_inputs.get("audio")
                or source_inputs.get("file")
            )
            extracted_refs.append({"input_key": input_key, "path": path})
        expected_paths = {ref.input_path for ref in request.references}
        extracted_paths = {str(item["path"]) for item in extracted_refs if item["path"]}
        references_match = expected_paths == extracted_paths

        if not prompt_matches or not references_match:
            raise WorkflowInjectionError(
                "COMFYUI_PROMPT_PARITY_FAILED: the api graph about to be "
                "submitted does not match the requested prompt/references "
                f"(prompt_matches={prompt_matches}, references_match={references_match})"
            )

        return {
            "prompt_text_sha256": hashlib.sha256(extracted_prompt.encode("utf-8")).hexdigest(),
            "reference_paths_sha256": hashlib.sha256(
                json.dumps(sorted(extracted_paths)).encode("utf-8")
            ).hexdigest(),
            "reference_count": len(extracted_refs),
            "match": True,
            "checked_at": datetime.now(UTC).isoformat(),
        }

    def _validate_request(
        self, request: WorkflowInjectionRequest, manifest: SemanticManifest
    ) -> None:
        if not request.references and not request.allow_no_references:
            raise WorkflowInjectionError("at least one reference is required")
        if request.references and not any(
            ref.slot_kind in {ReferenceSlotKind.PICTURE, ReferenceSlotKind.VIDEO}
            for ref in request.references
        ):
            raise WorkflowInjectionError("H3 does not accept audio-only references")
        active = set(request.active_speaker_keys)
        for ref in request.references:
            if ref.slot_kind is not ReferenceSlotKind.AUDIO:
                continue
            if ref.is_primary_voice and ref.speaker_key not in active:
                raise WorkflowInjectionError("INACTIVE_VOICE_REFERENCE_INJECTION")
        if manifest.workflow_mode is WorkflowMode.START:
            if request.clip_index == 1:
                if request.scene_transition_mode in {
                    SceneTransitionMode.SAME_SCENE_CONTINUATION,
                    SceneTransitionMode.SAME_SCENE_NEW_SHOT,
                }:
                    raise WorkflowInjectionError(
                        "Clip 1 cannot have a continuation scene transition mode"
                    )
            elif request.scene_transition_mode is SceneTransitionMode.NEW_SCENE_REESTABLISH:
                pass
            else:
                raise WorkflowInjectionError(
                    "START workflow is only valid for clip 1 or NEW_SCENE_REESTABLISH"
                )
            if (
                request.previous_canonical_latent is not None
                or request.previous_clip_index is not None
            ):
                raise WorkflowInjectionError("START workflow must not load a previous latent")
        else:
            if request.clip_index < 2:
                raise WorkflowInjectionError("CONTINUE workflow requires clip index 2 or greater")
            if request.scene_transition_mode is SceneTransitionMode.NEW_SCENE_REESTABLISH:
                raise WorkflowInjectionError(
                    "CONTINUE workflow is incompatible with NEW_SCENE_REESTABLISH"
                )
            if request.previous_clip_index != request.clip_index - 1:
                raise WorkflowInjectionError("CONTINUE must load exactly clip N-1")
            if request.silent_context_profile == "SILENT_VIDEO_ONLY_CONTEXT":
                if request.previous_canonical_video is None or not request.previous_canonical_video.is_file():
                    raise WorkflowInjectionError("previous approved raw video does not exist")
            else:
                path = request.previous_canonical_latent
                if path is None or not path.is_file():
                    raise WorkflowInjectionError("previous canonical latent does not exist")
        self._validate_context("video_context", request.video_context, manifest)
        self._validate_context("audio_context", request.audio_context, manifest)

    @staticmethod
    def _validate_context(name: str, value: int | None, manifest: SemanticManifest) -> None:
        if value is None:
            return
        control = getattr(manifest.capabilities, name)
        if control is None:
            raise WorkflowInjectionError(f"profile does not support {name}")
        if control.allowed_values and value not in control.allowed_values:
            raise WorkflowInjectionError(f"invalid {name}: {value}")
        if control.minimum is not None and value < control.minimum:
            raise WorkflowInjectionError(f"invalid {name}: {value}")
        if control.maximum is not None and value > control.maximum:
            raise WorkflowInjectionError(f"invalid {name}: {value}")

    @staticmethod
    def _set(
        api: dict[str, dict[str, Any]],
        manifest: SemanticManifest,
        role: str,
        input_name: str,
        value: Any,
    ) -> None:
        node_id = str(manifest.nodes[role].node_id)
        try:
            api[node_id]["inputs"][input_name] = value
        except KeyError as exc:
            raise WorkflowInjectionError(f"required semantic node is disabled: {role}") from exc

    @staticmethod
    def _inject_references(
        api: dict[str, dict[str, Any]],
        manifest: SemanticManifest,
        references: tuple[ReferenceInjection, ...],
    ) -> None:
        slots = {(slot.slot_kind, slot.slot_index): slot for slot in manifest.reference_slots}
        h3_node = api[str(manifest.nodes["h3_reference"].node_id)]
        h3_inputs = h3_node["inputs"]
        for slot in manifest.reference_slots:
            api.pop(str(slot.node_id), None)
            if slot.adapter_node_id is not None:
                api.pop(str(slot.adapter_node_id), None)
            h3_inputs.pop(_target_input(slot.slot_kind, slot.slot_index), None)
        if h3_node.get("class_type") == "MiniMaxH3ImageToVideo":
            h3_inputs.pop("first_frame", None)
            if references:
                ref = references[0]
                slot = slots.get((ref.slot_kind, ref.slot_index)) or slots.get((ReferenceSlotKind.PICTURE, 1))
                if slot is None:
                    raise WorkflowInjectionError("FL2VA I2V profile requires PICTURE slot 1")
                api[str(slot.node_id)] = {"class_type": slot.class_type, "inputs": {"image": ref.input_path}}
                h3_inputs["first_frame"] = [str(slot.node_id), 0]
            return
        # ReferenceBinding slot indexes are stable identity keys (for example,
        # Alberto may be bound to physical picture/audio slot 2).  H3,
        # however, resolves <Subject N>/<Picture N>/<Audio N>/<Video N> by the
        # compact order of the populated input fields for EVERY reference
        # family, not just audio.  Leaving ref_image_0/ref_audio_0 empty while
        # populating slot 1 makes the prompt tag and the runtime reference
        # disagree for a clip whose present subjects are non-contiguous (for
        # example, only the second preset member appears).  Keep the source
        # loader selected by the stable slot, but compact every H3 reference
        # family at injection, uniformly.
        rank_by_kind = _compact_index_ranks(references)
        for ref in references:
            try:
                slot = slots[(ref.slot_kind, ref.slot_index)]
            except KeyError as exc:
                raise WorkflowInjectionError(
                    f"profile has no {ref.slot_kind.value} slot {ref.slot_index}"
                ) from exc
            loader_input = {
                ReferenceSlotKind.PICTURE: "image",
                ReferenceSlotKind.AUDIO: "audio",
                ReferenceSlotKind.VIDEO: "file",
                ReferenceSlotKind.VIDEO_AUDIO: "file",
            }[ref.slot_kind]
            api[str(slot.node_id)] = {
                "class_type": slot.class_type,
                "inputs": {loader_input: ref.input_path},
            }
            source_id = slot.node_id
            if ref.slot_kind is ReferenceSlotKind.VIDEO:
                if slot.adapter_node_id is None:
                    raise WorkflowInjectionError("video slot has no semantic adapter binding")
                api[str(slot.adapter_node_id)] = {
                    "class_type": "GetVideoComponents",
                    "inputs": {"video": [str(slot.node_id), 0]},
                }
                source_id = slot.adapter_node_id
            effective_index = rank_by_kind[(ref.slot_kind, ref.slot_index)]
            h3_inputs[_target_input(ref.slot_kind, effective_index)] = [str(source_id), 0]

    @staticmethod
    def _validate_final(
        api: dict[str, dict[str, Any]],
        manifest: SemanticManifest,
        request: WorkflowInjectionRequest,
        video_context: int | None,
        audio_context: int | None,
    ) -> None:
        save = api[str(manifest.nodes["save_latent"].node_id)]["inputs"]
        if save.get("clip_index") != request.clip_index:
            raise WorkflowInjectionError("SAVE clip index invariant failed")
        if manifest.workflow_mode is WorkflowMode.CONTINUE:
            # SILENT_VIDEO_ONLY_CONTEXT (workflows/silent_profiles.py::
            # apply_video_only_context) deliberately removes the load_latent
            # node from the graph entirely -- there is no combined AV latent
            # to LOAD-clip-index-check in that profile, by design.
            if request.silent_context_profile != "SILENT_VIDEO_ONLY_CONTEXT":
                load = api[str(manifest.nodes["load_latent"].node_id)]["inputs"]
                if load.get("clip_index") != request.clip_index - 1:
                    raise WorkflowInjectionError("LOAD clip index invariant failed")
            if video_context is None or audio_context is None:
                raise WorkflowInjectionError("CONTINUE context values are required")
        # ComfyUI Autogrow inputs must use flat dotted keys; a nested form silently drops references (issue #15667).
        for key, value in api[str(manifest.nodes["h3_reference"].node_id)]["inputs"].items():
            if key.startswith(("ref_images", "ref_audios")) and not (
                re.fullmatch(r"ref_images\.ref_image_\d+|ref_audios\.ref_audio_\d+", key) and isinstance(value, list)
            ):
                raise WorkflowInjectionError(f"reference input must use a flat key: {key}")


def _compact_index_ranks(
    references: tuple[ReferenceInjection, ...],
) -> dict[tuple[ReferenceSlotKind, int], int]:
    """Rank each reference kind's distinct stable slot_index ascending, 1-based.

    H3 resolves every reference family by populated order, not by the raw
    stable slot number. This gives a deterministic (kind, slot_index) ->
    compact effective index mapping independent of ``references``'
    insertion order.
    """

    by_kind: dict[ReferenceSlotKind, list[int]] = {}
    for ref in references:
        by_kind.setdefault(ref.slot_kind, []).append(ref.slot_index)
    ranks: dict[tuple[ReferenceSlotKind, int], int] = {}
    for kind, indexes in by_kind.items():
        for rank, slot_index in enumerate(sorted(set(indexes)), start=1):
            ranks[(kind, slot_index)] = rank
    return ranks


def _target_input(kind: ReferenceSlotKind, index: int) -> str:
    stem = {
        ReferenceSlotKind.PICTURE: "ref_images.ref_image_",
        ReferenceSlotKind.VIDEO: "ref_videos.ref_video_",
        ReferenceSlotKind.AUDIO: "ref_audios.ref_audio_",
        ReferenceSlotKind.VIDEO_AUDIO: "ref_video_audios.ref_video_audio_",
    }[kind]
    return f"{stem}{index - 1}"


def _safe_relative_prefix(value: str, field_name: str) -> None:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "\\" in value or value.endswith("/"):
        raise ValueError(f"{field_name} must be a safe relative ComfyUI prefix")
