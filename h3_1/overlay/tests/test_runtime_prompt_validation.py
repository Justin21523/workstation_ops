from pathlib import Path

from h3_studio.workflows.runtime_validation import validate_runtime_api_prompt


def test_runtime_prompt_validation_catches_unstaged_load_images(tmp_path: Path) -> None:
    prompt = {
        "169": {"class_type": "LoadImage", "inputs": {"image": "references/luca.png"}},
        "170": {"class_type": "LoadImage", "inputs": {"image": "references/alberto.png"}},
    }
    object_info = {
        "LoadImage": {
            "input": {"required": {"image": [["other.png"], {"image_upload": True}]}},
        }
    }

    result = validate_runtime_api_prompt(prompt, object_info, input_root=tmp_path)

    assert not result.valid
    assert result.invalid_nodes == ("169", "170")
    assert any("not staged" in error for error in result.errors)


def test_runtime_prompt_validation_accepts_staged_required_inputs(tmp_path: Path) -> None:
    (tmp_path / "luca.png").write_bytes(b"image")
    prompt = {"1": {"class_type": "LoadImage", "inputs": {"image": "luca.png"}}}
    object_info = {"LoadImage": {"input": {"required": {"image": [["luca.png"]]}}}}

    result = validate_runtime_api_prompt(prompt, object_info, input_root=tmp_path)

    assert result.valid
