from __future__ import annotations

import json
from pathlib import Path

import pytest

from h3_studio.workflows.errors import WorkflowLoadError, WorkflowManifestError
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import (
    ManifestRegistry,
    SemanticManifest,
    validate_manifest_against_workflow,
)


def write_workflow(path: Path, *, node_type: str = "SaveVideo") -> None:
    path.write_text(
        json.dumps(
            {
                "version": 0.4,
                "nodes": [{"id": 92, "type": node_type, "widgets_values": ["original"]}],
                "links": [],
            }
        ),
        encoding="utf-8",
    )


def test_loader_returns_isolated_runtime_copy(tmp_path: Path) -> None:
    workflow_path = tmp_path / "workflow.json"
    write_workflow(workflow_path)
    loader = WorkflowTemplateLoader(tmp_path)

    loaded = loader.load("workflow.json")
    runtime_copy = loaded.clone_document()
    runtime_copy["nodes"][0]["widgets_values"][0] = "changed"

    assert loaded.document["nodes"][0]["widgets_values"][0] == "original"
    assert json.loads(workflow_path.read_text())["nodes"][0]["widgets_values"][0] == "original"
    assert len(loaded.sha256) == 64


@pytest.mark.parametrize("path", ["../workflow.json", "/tmp/workflow.json"])
def test_loader_rejects_paths_outside_template_root(tmp_path: Path, path: str) -> None:
    with pytest.raises(WorkflowLoadError, match="root"):
        WorkflowTemplateLoader(tmp_path).load(path)


def test_loader_rejects_duplicate_node_ids(tmp_path: Path) -> None:
    (tmp_path / "duplicate.json").write_text(
        json.dumps(
            {
                "version": 0.4,
                "nodes": [{"id": 1, "type": "A"}, {"id": 1, "type": "B"}],
                "links": [],
            }
        )
    )

    with pytest.raises(WorkflowLoadError, match="duplicate"):
        WorkflowTemplateLoader(tmp_path).load("duplicate.json")


def test_loader_lists_validated_json_templates(tmp_path: Path) -> None:
    write_workflow(tmp_path / "a.json", node_type="LoadImage")

    loaded = WorkflowTemplateLoader(tmp_path).list_templates()

    assert len(loaded) == 1
    assert loaded[0].path.name == "a.json"
    assert loaded[0].node_index[92]["type"] == "LoadImage"


def test_manifest_detects_class_type_mismatch(tmp_path: Path) -> None:
    (tmp_path / "workflow.json").write_text(
        json.dumps(
            {
                "version": 0.4,
                "nodes": [
                    {"id": 1, "type": "Prompt"},
                    {"id": 2, "type": "H3"},
                    {"id": 3, "type": "Seed"},
                    {"id": 4, "type": "Latent"},
                    {"id": 92, "type": "WrongNode"},
                ],
                "links": [],
            }
        ),
        encoding="utf-8",
    )
    manifest = SemanticManifest.model_validate(
        {
            "schema_version": 1,
            "profile_key": "minimal_start",
            "workflow_mode": "START",
            "template_filename": "workflow.json",
            "nodes": {
                "prompt": {"node_id": 1, "class_type": "Prompt"},
                "h3_reference": {"node_id": 2, "class_type": "H3"},
                "seed": {"node_id": 3, "class_type": "Seed"},
                "save_video": {"node_id": 92, "class_type": "SaveVideo"},
                "save_latent": {"node_id": 4, "class_type": "Latent"},
            },
            "capabilities": {"supports_start": True},
        }
    )
    loaded = WorkflowTemplateLoader(tmp_path).load("workflow.json")

    with pytest.raises(WorkflowManifestError, match="expected SaveVideo"):
        validate_manifest_against_workflow(manifest, loaded)


def test_builtin_manifests_match_discovered_h3_workflows() -> None:
    template_root = Path("/mnt/c/ai_tools/comfyui/user/default/workflows/MiniMax_H3_Custom")
    if not template_root.exists():
        pytest.skip("local H3 workflow root is unavailable")
    registry = ManifestRegistry.load_builtin()
    loader = WorkflowTemplateLoader(template_root)

    # P11 adds h3_p10_* candidate manifests whose templates are deliberately NOT
    # deployed to the protected root; they are validated in
    # test_p11_p10_workflow_integration.py against an isolated template root.
    production = [m for m in registry.all() if not m.profile_key.startswith("h3_p10_")]
    assert {manifest.profile_key for manifest in production} == {
        "h3_start_voicelock",
        "h3_continue_voicelock_22_22",
        "h3_continue_voicelock_22_5",
        "h3_empty_fl2va_i2v",
    }
    assert {m.profile_key for m in registry.all()} - {m.profile_key for m in production} == {
        "h3_p10_start",
        "h3_p10_continue_22_22",
        "h3_p10_speaker_switch_22_5",
    }
    for manifest in production:
        validate_manifest_against_workflow(manifest, loader.load(manifest.template_filename))
