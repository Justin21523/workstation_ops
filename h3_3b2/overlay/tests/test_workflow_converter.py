from __future__ import annotations

from h3_studio.workflows.converter import ui_workflow_to_api


def test_ui_converter_omits_frontend_only_markdown_note() -> None:
    document = {
        "nodes": [
            {
                "id": 116,
                "type": "MarkdownNote",
                "mode": 0,
                "inputs": [],
                "outputs": [],
                "widgets_values_named": {"text": "Human-readable workflow documentation only."},
            },
            {
                "id": 92,
                "type": "SaveVideo",
                "mode": 0,
                "inputs": [
                    {
                        "name": "filename_prefix",
                        "widget": {
                            "name": "filename_prefix",
                        },
                    }
                ],
                "outputs": [],
                "widgets_values_named": {
                    "filename_prefix": "video/candidate",
                },
            },
        ],
        "links": [],
    }

    api = ui_workflow_to_api(document)

    assert "116" not in api

    assert api == {
        "92": {
            "class_type": "SaveVideo",
            "inputs": {
                "filename_prefix": "video/candidate",
            },
        }
    }


def test_ui_converter_does_not_emit_markdown_note_class_type() -> None:
    document = {
        "nodes": [
            {
                "id": 1,
                "type": "MarkdownNote",
                "mode": 0,
                "inputs": [],
                "outputs": [],
                "widgets_values_named": {},
            },
            {
                "id": 2,
                "type": "PrimitiveInt",
                "mode": 0,
                "inputs": [],
                "outputs": [],
                "widgets_values_named": {},
            },
        ],
        "links": [],
    }

    api = ui_workflow_to_api(document)

    class_types = {node["class_type"] for node in api.values()}

    assert "MarkdownNote" not in class_types
    assert "PrimitiveInt" in class_types
