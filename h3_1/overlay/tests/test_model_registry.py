from __future__ import annotations

from pathlib import Path

from h3_studio.db.models import ModelArtifact
from h3_studio.production.model_registry import discover_models, register_models, verify_model
from h3_studio.qc.capabilities import list_adapter_capabilities


def test_registry_excludes_partial_cache_and_classifies_models(tmp_path: Path) -> None:
    valid = tmp_path / "vision" / "insightface" / "models" / "buffalo_l" / "w600k_r50.onnx"
    valid.parent.mkdir(parents=True)
    valid.write_bytes(b"face-model")
    partial = tmp_path / ".cache" / "model.safetensors"
    partial.parent.mkdir()
    partial.write_bytes(b"cache")
    incomplete = tmp_path / "video" / "model.safetensors.incomplete"
    incomplete.parent.mkdir(parents=True)
    incomplete.write_bytes(b"partial")

    found = discover_models(tmp_path)

    assert [item.path for item in found] == [valid]
    assert found[0].category == "FACE_IDENTITY"


def test_registry_register_and_verify_records_checksum(session, tmp_path: Path) -> None:
    model = tmp_path / "whisper" / "large-v3.pt"
    model.parent.mkdir()
    model.write_bytes(b"whisper-model")

    items = register_models(session, tmp_path)
    session.commit()
    verified = verify_model(session, items[0])

    assert verified.status == "CHECKSUM_VERIFIED"
    assert verified.checksum is not None
    assert verified.size_bytes == len(b"whisper-model")


def test_mmproj_is_registered_as_vlm_and_pair_enables_advisory_vlm(session, tmp_path: Path) -> None:
    main = tmp_path / "language" / "llm" / "Qwen3.6-35B-A3B-GGUF" / "Qwen3.6.gguf"
    projector = main.parent / "mmproj-F16.gguf"
    main.parent.mkdir(parents=True)
    main.write_bytes(b"main")
    projector.write_bytes(b"projector")

    items = register_models(session, tmp_path)
    for item in items:
        verify_model(session, item)
        item.status = "AVAILABLE"
    session.commit()

    capabilities = {item.adapter_id: item for item in list_adapter_capabilities(session)}
    assert capabilities["vlm_review"].status == "AVAILABLE_WITH_WARNING"
    assert capabilities["vlm_review"].model_path == projector.as_posix()


def test_existing_registry_row_updates_when_mmproj_classifier_is_refined(
    session, tmp_path: Path
) -> None:
    projector = tmp_path / "language" / "llm" / "mmproj-F16.gguf"
    projector.parent.mkdir(parents=True)
    projector.write_bytes(b"projector")
    legacy = ModelArtifact(
        canonical_path=projector.as_posix(),
        display_name=projector.name,
        category="LLM",
        capabilities_json=["LLM"],
        revision=projector.parent.name,
        size_bytes=projector.stat().st_size,
    )
    session.add(legacy)
    session.commit()

    register_models(session, tmp_path)
    session.refresh(legacy)
    assert legacy.category == "VLM"
    assert legacy.capabilities_json == ["VLM"]
