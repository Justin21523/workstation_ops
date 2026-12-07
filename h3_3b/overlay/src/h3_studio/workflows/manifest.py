# backend/src/h3_studio/workflows/manifest.py
from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from h3_studio.domain.enums import ReferenceSlotKind, WorkflowMode
from h3_studio.domain.workflow import ContextControl, WorkflowCapability
from h3_studio.workflows.errors import WorkflowManifestError
from h3_studio.workflows.loader import LoadedWorkflow


class SemanticNode(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    node_id: int = Field(ge=0)
    class_type: str = Field(min_length=1)


class ReferenceSlotNode(SemanticNode):
    slot_kind: ReferenceSlotKind
    slot_index: int = Field(ge=1)
    adapter_node_id: int | None = Field(default=None, ge=0)


class WorkflowDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    video_context: int | None = Field(default=None, ge=0)
    audio_context: int | None = Field(default=None, ge=0)
    ref_image_size: Literal["match", "max"] = "match"


class SemanticControl(BaseModel):
    """Capability inventory entry; source names stay inside the manifest layer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(min_length=1)
    label: str = Field(min_length=1)
    value_type: Literal["STRING", "INTEGER", "NUMBER", "BOOLEAN", "SELECT"]
    state: Literal["SUPPORTED", "PARTIAL", "FIXED", "PROTECTED", "UNSUPPORTED"]
    source: str = Field(min_length=1)
    default: Any = None
    overrideable: bool = False
    description: str = Field(min_length=1)
    options: tuple[str, ...] = ()


class SemanticManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    profile_key: str = Field(min_length=1, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    workflow_mode: WorkflowMode
    template_filename: str
    template_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    nodes: dict[str, SemanticNode]
    reference_slots: tuple[ReferenceSlotNode, ...] = ()
    capabilities: WorkflowCapability
    defaults: WorkflowDefaults = WorkflowDefaults()
    manifest_version: int = Field(default=1, ge=1)
    controls: tuple[SemanticControl, ...] = ()

    @field_validator("template_filename")
    @classmethod
    def validate_template_filename(cls, value: str) -> str:
        if Path(value).name != value or value in {"", ".", ".."}:
            raise ValueError("template_filename must be a plain filename")
        return value

    @model_validator(mode="after")
    def validate_semantic_roles(self) -> SemanticManifest:
        common_roles = {"prompt", "h3_reference", "seed", "save_video", "save_latent"}
        required = set(common_roles)
        if self.workflow_mode is WorkflowMode.CONTINUE:
            required.update({"load_latent", "motion_context", "trim_context", "audio_context"})
        missing = required.difference(self.nodes)
        if missing:
            raise ValueError(f"manifest is missing semantic roles: {', '.join(sorted(missing))}")
        role_node_ids = [node.node_id for node in self.nodes.values()]
        if len(role_node_ids) != len(set(role_node_ids)):
            raise ValueError("semantic roles must not reuse a node id")
        slot_keys = [(slot.slot_kind, slot.slot_index) for slot in self.reference_slots]
        if len(slot_keys) != len(set(slot_keys)):
            raise ValueError("reference slot kind/index pairs must be unique")
        slot_node_ids = [slot.node_id for slot in self.reference_slots]
        if len(slot_node_ids) != len(set(slot_node_ids)):
            raise ValueError("reference slots must not reuse a node id")
        slot_limits = {
            ReferenceSlotKind.PICTURE: self.capabilities.picture_slots,
            ReferenceSlotKind.VIDEO: self.capabilities.video_slots,
            ReferenceSlotKind.AUDIO: self.capabilities.audio_slots,
            ReferenceSlotKind.VIDEO_AUDIO: self.capabilities.paired_video_audio_slots,
        }
        for slot in self.reference_slots:
            if slot.slot_index > slot_limits[slot.slot_kind]:
                raise ValueError(
                    f"{slot.slot_kind.value} slot {slot.slot_index} exceeds declared capability"
                )
        if self.workflow_mode is WorkflowMode.START and not self.capabilities.supports_start:
            raise ValueError("START manifest must declare supports_start")
        if self.workflow_mode is WorkflowMode.CONTINUE and not self.capabilities.supports_continue:
            raise ValueError("CONTINUE manifest must declare supports_continue")
        _validate_default_context(
            "video_context", self.defaults.video_context, self.capabilities.video_context
        )
        _validate_default_context(
            "audio_context", self.defaults.audio_context, self.capabilities.audio_context
        )
        return self


class ManifestRegistry:
    def __init__(self, manifests: dict[str, SemanticManifest]) -> None:
        self._manifests = manifests

    @classmethod
    def load_builtin(cls) -> ManifestRegistry:
        root = files("h3_studio.resources.workflow_manifests")
        manifests: dict[str, SemanticManifest] = {}
        for resource in sorted(root.iterdir(), key=lambda item: item.name):
            # The package also contains read-only ComfyUI workflow templates.
            # Only the lowercase h3_* files are semantic manifests; template
            # JSON has a completely different schema and must not be parsed here.
            if not resource.name.endswith(".json") or not resource.name.startswith("h3_"):
                continue
            try:
                manifest = SemanticManifest.model_validate_json(
                    resource.read_text(encoding="utf-8")
                )
            except (ValueError, json.JSONDecodeError) as exc:
                raise WorkflowManifestError(f"invalid manifest: {resource.name}") from exc
            if manifest.profile_key in manifests:
                raise WorkflowManifestError(
                    f"duplicate workflow profile key: {manifest.profile_key}"
                )
            manifests[manifest.profile_key] = manifest
        if not manifests:
            raise WorkflowManifestError("no built-in workflow manifests found")
        return cls(manifests)

    def get(self, profile_key: str) -> SemanticManifest:
        try:
            return self._manifests[profile_key]
        except KeyError as exc:
            raise WorkflowManifestError(f"unknown workflow profile: {profile_key}") from exc

    def all(self) -> tuple[SemanticManifest, ...]:
        return tuple(self._manifests[key] for key in sorted(self._manifests))


def validate_manifest_against_workflow(
    manifest: SemanticManifest, workflow: LoadedWorkflow
) -> None:
    if manifest.template_sha256 is not None and manifest.template_sha256 != workflow.sha256:
        raise WorkflowManifestError(
            f"template sha256 mismatch for {manifest.profile_key}: "
            f"expected {manifest.template_sha256}, found {workflow.sha256}"
        )
    for role, binding in manifest.nodes.items():
        _validate_node(workflow, binding, role)
    for slot in manifest.reference_slots:
        role = f"{slot.slot_kind.value.lower()}_{slot.slot_index}"
        _validate_node(workflow, slot, role)
        if slot.adapter_node_id is not None:
            adapter = workflow.node_index.get(slot.adapter_node_id)
            if adapter is None or adapter.get("type") != "GetVideoComponents":
                raise WorkflowManifestError(
                    f"semantic role {role} references invalid video adapter {slot.adapter_node_id}"
                )


def _validate_node(workflow: LoadedWorkflow, binding: SemanticNode, role: str) -> None:
    node = workflow.node_index.get(binding.node_id)
    if node is None:
        raise WorkflowManifestError(
            f"semantic role {role} references missing node {binding.node_id}"
        )
    if node["type"] != binding.class_type:
        raise WorkflowManifestError(
            f"semantic role {role} expected {binding.class_type} at node {binding.node_id}, "
            f"found {node['type']}"
        )


def _validate_default_context(
    field_name: str, value: int | None, control: ContextControl | None
) -> None:
    if value is None:
        return
    if control is None:
        raise ValueError(f"{field_name} default requires a declared context control")
    allowed_values = control.allowed_values
    if allowed_values and value not in allowed_values:
        raise ValueError(f"{field_name} default is not an allowed value")
    if control.minimum is not None and value < control.minimum:
        raise ValueError(f"{field_name} default is below the minimum")
    if control.maximum is not None and value > control.maximum:
        raise ValueError(f"{field_name} default exceeds the maximum")
