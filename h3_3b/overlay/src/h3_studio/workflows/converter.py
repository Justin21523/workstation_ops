# backend/src/h3_studio/workflows/converter.py
from __future__ import annotations

from typing import Any

from h3_studio.workflows.errors import WorkflowConversionError

_FRONTEND_ONLY_NODE_TYPES = frozenset(
    {
        "MarkdownNote",
    }
)


def ui_workflow_to_api(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Convert the supported ComfyUI UI graph into an API prompt without executing it."""
    nodes = document.get("nodes")
    links = document.get("links")
    if not isinstance(nodes, list) or not isinstance(links, list):
        raise WorkflowConversionError("workflow must contain node and link lists")

    link_index: dict[int, list[Any]] = {}
    for link in links:
        if not isinstance(link, list) or len(link) < 6 or not isinstance(link[0], int):
            raise WorkflowConversionError("workflow contains an invalid link")
        if link[0] in link_index:
            raise WorkflowConversionError(f"duplicate workflow link id: {link[0]}")
        link_index[link[0]] = link

    included: dict[int, dict[str, Any]] = {}
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("id"), int):
            raise WorkflowConversionError("workflow contains an invalid node")
        node_type = node.get("type")

        # ComfyUI UI workflows may contain frontend-only annotation nodes.
        # They are serialized in the editable graph but are not executable
        # server nodes and must never appear in the /prompt API payload.
        if node_type in _FRONTEND_ONLY_NODE_TYPES:
            continue

        mode = node.get("mode", 0)
        if mode == 2:
            continue
        if mode not in (0, 1):
            raise WorkflowConversionError(
                f"unsupported ComfyUI node mode {mode} at node {node['id']}"
            )
        included[node["id"]] = node

    result: dict[str, dict[str, Any]] = {}
    for node_id, node in included.items():
        class_type = node.get("type")
        inputs = node.get("inputs", [])
        named = node.get("widgets_values_named", {})
        if not isinstance(class_type, str) or not isinstance(inputs, list):
            raise WorkflowConversionError(f"node {node_id} has an invalid API shape")
        if not isinstance(named, dict):
            raise WorkflowConversionError(f"node {node_id} has invalid named widgets")
        api_inputs: dict[str, Any] = {}
        for input_item in inputs:
            if not isinstance(input_item, dict) or not isinstance(input_item.get("name"), str):
                raise WorkflowConversionError(f"node {node_id} contains an invalid input")
            name = input_item["name"]
            link_id = input_item.get("link")
            if isinstance(link_id, int):
                try:
                    link = link_index[link_id]
                except KeyError as exc:
                    raise WorkflowConversionError(
                        f"node {node_id} references missing link"
                    ) from exc
                if link[3] != node_id:
                    raise WorkflowConversionError(f"link {link_id} targets the wrong node")
                origin_id, origin_slot = link[1], link[2]
                if origin_id not in included:
                    # ComfyUI retains stale links to muted optional nodes in UI JSON.
                    # Its frontend omits those inputs from the API prompt.
                    continue
                api_inputs[name] = [str(origin_id), origin_slot]
            elif "widget" in input_item:
                if name not in named:
                    # Frontend-only upload/audio preview controls are not backend inputs.
                    continue
                api_inputs[name] = named[name]
        result[str(node_id)] = {"class_type": class_type, "inputs": api_inputs}
    return result
