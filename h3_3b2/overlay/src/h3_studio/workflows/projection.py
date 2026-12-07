"""Project validated workflow templates into a frontend-safe semantic read model."""

from __future__ import annotations

import math
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from h3_studio.domain.enums import WorkflowMode
from h3_studio.workflows.loader import LoadedWorkflow, WorkflowTemplateLoader
from h3_studio.workflows.manifest import SemanticControl, SemanticManifest

ControlSource = Literal["TEMPLATE", "PROJECT", "EPISODE", "CANDIDATE", "RUNTIME_DERIVED"]
ControlState = Literal["SUPPORTED", "PARTIAL", "FIXED", "PROTECTED", "UNSUPPORTED"]
_NO_VALUE = object()


class WorkflowControlProjection(BaseModel):
    """One semantic control with its effective value and provenance."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    display_name: str
    description: str
    category: str
    value_type: str
    effective_value: Any
    template_default: Any
    source: ControlSource
    allowed_values: tuple[Any, ...] = ()
    recommended_range: tuple[float, float] | None = None
    production_validation_state: ControlState
    editable: bool
    resettable: bool
    requires_warning: bool
    reason: str | None = None


class WorkflowReferenceCapabilityProjection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    picture_slots: int = Field(ge=0)
    video_slots: int = Field(ge=0)
    audio_slots: int = Field(ge=0)
    paired_video_audio_slots: int = Field(ge=0)
    paired_video_audio_state: str


class WorkflowProjection(BaseModel):
    """Frontend contract; native node IDs remain outside this normal read model."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    profile_key: str
    workflow_mode: WorkflowMode
    template_filename: str
    template_checksum: str
    template_version: str
    manifest_version: int
    controls: tuple[WorkflowControlProjection, ...]
    reference_capabilities: WorkflowReferenceCapabilityProjection


class WorkflowRuntimeGeometry(BaseModel):
    """Measured duration geometry derived from a validated workflow graph."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    profile_key: str
    template_checksum: str
    fps: float = Field(gt=0)
    requested_duration_sec: float = Field(gt=0)
    output_frames: int = Field(gt=0)
    video_context_frames: int = Field(default=0, ge=0)
    audio_context_frames: int = Field(default=0, ge=0)
    effective_new_duration_sec: float = Field(gt=0)


class _GraphValue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    value: Any
    linked: bool


class _GraphReader:
    """Read effective graph values, respecting links before local widgets."""

    def __init__(self, workflow: LoadedWorkflow) -> None:
        self.workflow = workflow
        self.links = {
            int(link[0]): (int(link[1]), int(link[2]))
            for link in workflow.document.get("links", [])
            if isinstance(link, list) and len(link) >= 3
        }

    def input(self, node_id: int, input_name: str) -> _GraphValue | None:
        node = self.workflow.node_index[node_id]
        input_data = next(
            (item for item in node.get("inputs", []) if item.get("name") == input_name),
            None,
        )
        if input_data is None:
            return None
        link_id = input_data.get("link")
        if link_id is not None and link_id in self.links:
            source_id, output_index = self.links[int(link_id)]
            return _GraphValue(
                value=self.output(source_id, output_index),
                linked=True,
            )
        widget_name = (input_data.get("widget") or {}).get("name")
        if widget_name:
            value = self.widget(node_id, str(widget_name))
            if value is not None:
                return _GraphValue(value=value, linked=False)
        return None

    def widget(self, node_id: int, name: str) -> Any:
        node = self.workflow.node_index[node_id]
        named = node.get("widgets_values_named")
        if isinstance(named, dict) and name in named:
            return named[name]
        return None

    def output(self, node_id: int, output_index: int) -> Any:
        node = self.workflow.node_index[node_id]
        node_type = node.get("type")
        named = node.get("widgets_values_named")
        if node_type in {"PrimitiveInt", "PrimitiveFloat", "PrimitiveBoolean"}:
            return named.get("value") if isinstance(named, dict) else None
        if node_type == "PrimitiveStringMultiline":
            return named.get("value") if isinstance(named, dict) else None
        if node_type == "ResolutionSelector":
            if output_index == 0:
                return self.widget(node_id, "width")
            if output_index == 1:
                return self.widget(node_id, "height")
        if node_type == "ComfyMathExpression":
            expression = self.widget(node_id, "expression")
            expression_text = str(expression or "")
            fps_match = re.search(r"a\s*\*\s*([0-9]+(?:\.[0-9]+)?)", expression_text)
            alignment_match = re.search(r"%\s*([0-9]+)", expression_text)
            if fps_match:
                upstream = next(
                    (item for item in node.get("inputs", []) if item.get("name") == "values.a"),
                    None,
                )
                if upstream and upstream.get("link") in self.links:
                    source_id, source_output = self.links[int(upstream["link"])]
                    seconds = self.output(source_id, source_output)
                    if isinstance(seconds, (int, float)):
                        fps = float(fps_match.group(1))
                        frames = max(5, round(float(seconds) * fps))
                        alignment = int(alignment_match.group(1)) if alignment_match else 1
                        return frames + (5 - frames % alignment) % alignment
        return None


def project_workflow(
    manifest: SemanticManifest,
    loader: WorkflowTemplateLoader,
    *,
    project_overrides: dict[str, Any] | None = None,
    episode_overrides: dict[str, Any] | None = None,
    candidate_overrides: dict[str, Any] | None = None,
) -> WorkflowProjection:
    """Resolve actual template links, then apply only manifest-declared overrides."""

    loaded = loader.load(manifest.template_filename)
    reader = _GraphReader(loaded)
    graph_defaults = _template_values(manifest, reader)
    controls = tuple(
        _project_control(
            control,
            effective=graph_defaults.get(control.key, control.default),
            template_default=graph_defaults.get(control.key, control.default),
            project_override=(project_overrides or {}).get(control.key),
            episode_override=(episode_overrides or {}).get(control.key),
            candidate_override=(candidate_overrides or {}).get(control.key),
            manifest=manifest,
        )
        for control in manifest.controls
    )
    return WorkflowProjection(
        profile_key=manifest.profile_key,
        workflow_mode=manifest.workflow_mode,
        template_filename=manifest.template_filename,
        template_checksum=loaded.sha256,
        template_version=loaded.version,
        manifest_version=manifest.manifest_version,
        controls=controls,
        reference_capabilities=WorkflowReferenceCapabilityProjection(
            picture_slots=manifest.capabilities.picture_slots,
            video_slots=manifest.capabilities.video_slots,
            audio_slots=manifest.capabilities.audio_slots,
            paired_video_audio_slots=manifest.capabilities.paired_video_audio_slots,
            paired_video_audio_state=(
                "PARTIAL" if manifest.capabilities.paired_video_audio_slots == 0 else "SUPPORTED"
            ),
        ),
    )


def _template_values(manifest: SemanticManifest, reader: _GraphReader) -> dict[str, Any]:
    h3_id = manifest.nodes["h3_reference"].node_id
    resolution_id = _node_id(reader, "ResolutionSelector")
    duration_id = _node_id(reader, "PrimitiveFloat")
    trim_id = _node_id(reader, "MiniMaxH3MotionContextTrim")
    turbo_id = _node_id(reader, "PrimitiveBoolean")
    full_steps_id = _node_id(reader, "PrimitiveInt", value=20)
    turbo_steps_id = _node_id(reader, "PrimitiveInt", value=4)
    lora_id = _node_id(reader, "LoraLoaderModelOnly")
    sampler_id = _node_id(reader, "KSamplerSelect")
    scheduler_id = _node_id(reader, "BasicScheduler")
    values: dict[str, Any] = {
        "ref_image_size": (
            reader.widget(h3_id, "ref_image_size") or manifest.defaults.ref_image_size
        ),
        "aspect_ratio": reader.widget(resolution_id, "aspect_ratio") if resolution_id else None,
        "megapixels": reader.widget(resolution_id, "megapixels") if resolution_id else None,
        "clip_duration": reader.widget(duration_id, "value") if duration_id else None,
        "fps": reader.widget(trim_id, "fps") if trim_id else 24,
        "turbo_enabled": reader.widget(turbo_id, "value") if turbo_id else False,
        "full_steps": reader.widget(full_steps_id, "value") if full_steps_id else 20,
        "turbo_steps": reader.widget(turbo_steps_id, "value") if turbo_steps_id else 4,
        "lora_strength": reader.widget(lora_id, "strength_model") if lora_id else 1,
        "sampler": reader.widget(sampler_id, "sampler_name") if sampler_id else None,
        "scheduler": reader.widget(scheduler_id, "scheduler") if scheduler_id else None,
        "denoise": reader.widget(scheduler_id, "denoise") if scheduler_id else None,
        "seed": None,
        "output_prefix": None,
        "latent_index": None,
        "resolution": _resolution(reader, h3_id, resolution_id),
        "video_context": manifest.defaults.video_context,
        "audio_context": manifest.defaults.audio_context,
        "latent_chain": (
            "START: no previous LOAD; SAVE current candidate"
            if manifest.workflow_mode is WorkflowMode.START
            else "LOAD approved canonical N-1; SAVE current candidate N"
        ),
    }
    if manifest.workflow_mode is WorkflowMode.CONTINUE:
        motion_id = manifest.nodes["motion_context"].node_id
        audio_id = manifest.nodes["audio_context"].node_id
        motion_context = reader.widget(motion_id, "context_length")
        audio_context = reader.input(motion_id, "audio_context_length")
        values["video_context"] = int(motion_context) if motion_context is not None else None
        values["audio_context"] = (
            audio_context.value if audio_context else reader.widget(audio_id, "value")
        )
    return values


def resolve_workflow_runtime_geometry(
    manifest: SemanticManifest, loader: WorkflowTemplateLoader
) -> WorkflowRuntimeGeometry:
    """Resolve effective duration from the same graph used for injection."""

    loaded = loader.load(manifest.template_filename)
    reader = _GraphReader(loaded)
    values = _template_values(manifest, reader)
    fps = values.get("fps")
    duration = values.get("clip_duration")
    trim_id = _node_id(reader, "MiniMaxH3MotionContextTrim")
    motion_id = manifest.nodes.get("motion_context")
    expression_id = _node_id(reader, "ComfyMathExpression")
    if not isinstance(fps, (int, float)) or not isinstance(duration, (int, float)):
        raise ValueError("WORKFLOW_RUNTIME_GEOMETRY_UNRESOLVED")
    output_frames = reader.output(expression_id, 0) if expression_id is not None else None
    if not isinstance(output_frames, int) or output_frames <= 0:
        raise ValueError("WORKFLOW_RUNTIME_GEOMETRY_UNRESOLVED")
    video_context = 0
    audio_context = 0
    if manifest.workflow_mode is WorkflowMode.CONTINUE:
        if motion_id is None:
            raise ValueError("WORKFLOW_RUNTIME_GEOMETRY_UNRESOLVED")
        motion_value = reader.widget(motion_id.node_id, "context_length")
        audio_value = values.get("audio_context")
        if isinstance(motion_value, str) and motion_value.isdigit():
            motion_value = int(motion_value)
        if not isinstance(motion_value, (int, float)) or not isinstance(audio_value, int):
            raise ValueError("WORKFLOW_RUNTIME_GEOMETRY_UNRESOLVED")
        video_context = int(motion_value)
        audio_context = audio_value
    if trim_id is None and manifest.workflow_mode is WorkflowMode.CONTINUE:
        raise ValueError("WORKFLOW_RUNTIME_GEOMETRY_UNRESOLVED")
    effective_frames = output_frames - video_context
    if effective_frames <= 0:
        raise ValueError("WORKFLOW_RUNTIME_GEOMETRY_UNRESOLVED")
    return WorkflowRuntimeGeometry(
        profile_key=manifest.profile_key,
        template_checksum=loaded.sha256,
        fps=float(fps),
        requested_duration_sec=float(duration),
        output_frames=output_frames,
        video_context_frames=video_context,
        audio_context_frames=audio_context,
        effective_new_duration_sec=effective_frames / float(fps),
    )


def _resolution(reader: _GraphReader, _h3_id: int, resolution_id: int | None) -> str | None:
    if resolution_id is None:
        return None
    aspect = reader.widget(resolution_id, "aspect_ratio")
    megapixels = reader.widget(resolution_id, "megapixels")
    if not isinstance(aspect, str) or not isinstance(megapixels, (int, float)):
        return None
    ratio_text = aspect.split(" ", 1)[0]
    try:
        ratio_width, ratio_height = (float(item) for item in ratio_text.split(":"))
        width = (
            round(math.sqrt(float(megapixels) * 1_000_000 * ratio_width / ratio_height) / 32) * 32
        )
        height = round(width * ratio_height / ratio_width / 32) * 32
        return f"{width}x{height}"
    except (ValueError, ZeroDivisionError):
        return None


def _project_control(
    control: SemanticControl,
    *,
    effective: Any,
    template_default: Any,
    project_override: Any,
    episode_override: Any,
    candidate_override: Any,
    manifest: SemanticManifest,
) -> WorkflowControlProjection:
    state = control.state
    override = candidate_override
    source: ControlSource = "TEMPLATE"
    if override is not None:
        source = "CANDIDATE"
    elif episode_override is not None:
        override = episode_override
        source = "EPISODE"
    elif override is None and project_override is not None:
        override = project_override
        source = "PROJECT"
    if override is not None:
        if not control.overrideable or state != "SUPPORTED":
            raise ValueError(f"workflow control is not safely overrideable: {control.key}")
        effective = override
    elif (
        control.key in {"video_context", "audio_context"}
        and manifest.workflow_mode is not WorkflowMode.START
    ):
        source = "TEMPLATE"
    elif control.source.startswith("runtime_"):
        source = "RUNTIME_DERIVED"
    else:
        source = "TEMPLATE"
    reason = control.description if state in {"PARTIAL", "UNSUPPORTED"} else None
    return WorkflowControlProjection(
        key=control.key,
        display_name=control.label,
        description=control.description,
        category=_category(control.key),
        value_type=control.value_type,
        effective_value=effective,
        template_default=template_default,
        source=source,
        allowed_values=control.options,
        production_validation_state=state,
        editable=control.overrideable and state == "SUPPORTED",
        resettable=control.overrideable and state == "SUPPORTED",
        requires_warning=state in {"PARTIAL", "UNSUPPORTED"},
        reason=reason,
    )


def _category(key: str) -> str:
    if key in {
        "aspect_ratio",
        "megapixels",
        "resolution",
        "clip_duration",
        "fps",
        "ref_image_size",
    }:
        return "GENERATION"
    if key in {
        "turbo_enabled",
        "full_steps",
        "turbo_steps",
        "lora_strength",
        "sampler",
        "scheduler",
        "denoise",
    }:
        return "PERFORMANCE"
    if key in {"video_context", "audio_context", "latent_chain", "latent_index"}:
        return "CONTINUITY"
    if key in {"seed", "output_prefix"}:
        return "RUNTIME"
    return "WORKFLOW"


def _node_id(reader: _GraphReader, node_type: str, *, value: Any = _NO_VALUE) -> int | None:
    for node_id, node in reader.workflow.node_index.items():
        if node.get("type") != node_type:
            continue
        if value is _NO_VALUE:
            return node_id
        named = node.get("widgets_values_named")
        if isinstance(named, dict) and named.get("value") == value:
            return node_id
    return None
