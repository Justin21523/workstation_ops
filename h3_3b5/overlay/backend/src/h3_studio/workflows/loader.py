# backend/src/h3_studio/workflows/loader.py
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from h3_studio.workflows.errors import WorkflowLoadError


@dataclass(frozen=True, slots=True)
class LoadedWorkflow:
    path: Path
    sha256: str
    version: str
    document: dict[str, Any]
    node_index: dict[int, dict[str, Any]]

    def clone_document(self) -> dict[str, Any]:
        """Return an isolated runtime copy; the source document remains untouched."""
        return copy.deepcopy(self.document)


class WorkflowTemplateLoader:
    def __init__(self, template_root: Path, *, max_bytes: int = 16 * 1024 * 1024) -> None:
        self.template_root = template_root.expanduser().resolve()
        self.max_bytes = max_bytes

    def load(self, template_filename: str) -> LoadedWorkflow:
        path = self._resolve_template(template_filename)
        try:
            size = path.stat().st_size
        except FileNotFoundError as exc:
            raise WorkflowLoadError(f"workflow template not found: {template_filename}") from exc
        if not path.is_file():
            raise WorkflowLoadError(f"workflow template is not a file: {template_filename}")
        if size > self.max_bytes:
            raise WorkflowLoadError(f"workflow template exceeds {self.max_bytes} bytes")
        raw = path.read_bytes()
        try:
            document = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise WorkflowLoadError(
                f"workflow template is invalid JSON: {template_filename}"
            ) from exc
        if not isinstance(document, dict):
            raise WorkflowLoadError("workflow template root must be an object")
        nodes = document.get("nodes")
        links = document.get("links")
        version = document.get("version")
        if not isinstance(nodes, list) or not isinstance(links, list) or version is None:
            raise WorkflowLoadError("expected a ComfyUI UI workflow with nodes, links, and version")
        node_index: dict[int, dict[str, Any]] = {}
        for node in nodes:
            if not isinstance(node, dict) or not isinstance(node.get("id"), int):
                raise WorkflowLoadError("workflow contains an invalid node")
            node_id = node["id"]
            if node_id in node_index:
                raise WorkflowLoadError(f"workflow contains duplicate node id: {node_id}")
            if not isinstance(node.get("type"), str):
                raise WorkflowLoadError(f"workflow node {node_id} has no class type")
            node_index[node_id] = node
        return LoadedWorkflow(
            path=path,
            sha256=hashlib.sha256(raw).hexdigest(),
            version=str(version),
            document=document,
            node_index=node_index,
        )

    def list_templates(self) -> tuple[LoadedWorkflow, ...]:
        """Load every JSON UI workflow directly under the configured root."""
        return tuple(
            self.load(path.name)
            for path in sorted(self.template_root.glob("*.json"))
            if path.name != "workflow_index.json"
        )

    def _resolve_template(self, template_filename: str) -> Path:
        if not template_filename or Path(template_filename).is_absolute():
            raise WorkflowLoadError("workflow template path must be relative to the template root")
        candidate = (self.template_root / template_filename).resolve()
        if not candidate.is_relative_to(self.template_root):
            raise WorkflowLoadError("workflow template path escapes the configured root")
        if not candidate.is_file():
            builtin_root = (Path(__file__).resolve().parents[1] / "resources" / "workflow_manifests").resolve()
            builtin = (builtin_root / template_filename).resolve()
            if builtin.is_relative_to(builtin_root) and builtin.is_file():
                return builtin
        return candidate
