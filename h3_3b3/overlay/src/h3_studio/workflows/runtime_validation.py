"""Offline validation for an injected ComfyUI API prompt.

This module deliberately performs no network request.  It validates the exact
in-memory prompt that would be submitted and reports input-file problems that
ComfyUI would otherwise only reveal after a real submission.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any


@dataclass(frozen=True, slots=True)
class RuntimePromptValidation:
    valid: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...] = ()
    invalid_nodes: tuple[str, ...] = ()


def validate_runtime_api_prompt(
    prompt: Mapping[str, Any],
    object_info: Mapping[str, Any],
    *,
    input_root: Path | None = None,
) -> RuntimePromptValidation:
    """Validate node classes, required inputs, and LoadImage files offline."""
    errors: list[str] = []
    invalid_nodes: set[str] = set()
    for node_id, node in prompt.items():
        if not isinstance(node, Mapping):
            errors.append(f"node {node_id} is not an object")
            invalid_nodes.add(str(node_id))
            continue
        class_type = node.get("class_type")
        inputs = node.get("inputs")
        if not isinstance(class_type, str) or not isinstance(inputs, Mapping):
            errors.append(f"node {node_id} has an invalid API shape")
            invalid_nodes.add(str(node_id))
            continue
        definition = object_info.get(class_type)
        if not isinstance(definition, Mapping):
            errors.append(f"node {node_id} uses unavailable class {class_type}")
            invalid_nodes.add(str(node_id))
            continue
        input_meta = definition.get("input")
        required = input_meta.get("required", {}) if isinstance(input_meta, Mapping) else {}
        if isinstance(required, Mapping):
            for name in required:
                # ComfyMathExpression's autogrow COMFY_AUTOGROW_V3 input is
                # represented as values.<name> entries in the API prompt.
                if name == "values" and any(
                    str(input_name).startswith("values.") for input_name in inputs
                ):
                    continue
                if name not in inputs:
                    errors.append(f"node {node_id} ({class_type}) is missing required input {name}")
                    invalid_nodes.add(str(node_id))
        if class_type == "LoadImage" and isinstance(inputs.get("image"), str):
            image = PurePosixPath(inputs["image"])
            if image.is_absolute() or ".." in image.parts or "\\" in inputs["image"]:
                errors.append(f"node {node_id} LoadImage path is unsafe")
                invalid_nodes.add(str(node_id))
            elif input_root is not None and not (input_root / Path(*image.parts)).is_file():
                errors.append(
                    f"node {node_id} LoadImage file is not staged in ComfyUI input: "
                    f"{inputs['image']}"
                )
                invalid_nodes.add(str(node_id))
            choices = _input_choices(required.get("image")) if isinstance(required, Mapping) else ()
            if choices and inputs["image"] not in choices:
                errors.append(
                    f"node {node_id} LoadImage image is not available to ComfyUI: {inputs['image']}"
                )
                invalid_nodes.add(str(node_id))
    return RuntimePromptValidation(
        valid=not errors,
        errors=tuple(errors),
        invalid_nodes=tuple(sorted(invalid_nodes)),
    )


def _input_choices(metadata: Any) -> tuple[str, ...]:
    if not isinstance(metadata, (list, tuple)) or not metadata:
        return ()
    values = metadata[0]
    if not isinstance(values, (list, tuple)):
        return ()
    return tuple(value for value in values if isinstance(value, str))
