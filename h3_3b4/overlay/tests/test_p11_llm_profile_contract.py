"""P11: typed LLM role profiles. CPU-only; describes, never switches."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from h3_studio.integrations.llm.profile_manifest import (
    LLMProfileManifest,
    LLMProfileRegistry,
    LLMRole,
    ProfileUseRequest,
)


def test_all_four_roles_are_registered_with_single_r9700_group() -> None:
    registry = LLMProfileRegistry.load_builtin()
    assert {m.role for m in registry.all()} == set(LLMRole)
    assert {m.exclusive_gpu_group for m in registry.all()} == {"r9700"}
    assert all(m.endpoint_ownership == "EXTERNAL" for m in registry.all())


def test_creative_writer_is_cydonia_q6_k_l_with_no_validated_context() -> None:
    m = LLMProfileRegistry.load_builtin().get(LLMRole.CREATIVE_WRITER)
    assert m.model.path.endswith("TheDrummer_Cydonia-24B-v4.3-Q6_K_L.gguf")
    assert m.model.sha256 == "15097bbdec831210a17a1a40b7d5ddbc1e387d3bceb178e112f8dd93c101794e"
    assert m.prompt_format.gguf_architecture == "llama"
    assert m.context.validated_contexts == ()
    assert m.context.planned_contexts == (8192, 16384)
    assert m.context.experimental_contexts == (32768,)
    assert m.structured_output.json_schema_grammar == "UNTESTED"
    assert m.allowed_outputs == ("creative_draft",)


def test_cydonia_asset_size_matches_disk_when_present() -> None:
    m = LLMProfileRegistry.load_builtin().get(LLMRole.CREATIVE_WRITER)
    path = Path(m.model.path)
    assert path.is_file(), f"BLOCKED: {path} not found"
    assert path.stat().st_size == m.model.size_bytes


@pytest.mark.parametrize(
    "forbidden", ["canonical_write", "raw_db", "shell", "gpu_process_control", "comfyui_prompt"]
)
def test_roles_cannot_be_granted_authority_outputs(forbidden: str) -> None:
    data = LLMProfileRegistry.load_builtin().get(LLMRole.CREATIVE_WRITER).model_dump(mode="json")
    data["allowed_outputs"] = ["creative_draft", forbidden]
    with pytest.raises(ValidationError):
        LLMProfileManifest.model_validate(data)


def test_asset_verified_requires_hash() -> None:
    data = LLMProfileRegistry.load_builtin().get(LLMRole.CREATIVE_WRITER).model_dump(mode="json")
    data["model"]["sha256"] = None
    with pytest.raises(ValidationError):
        LLMProfileManifest.model_validate(data)


def test_context_cannot_exceed_declared_model_context() -> None:
    data = LLMProfileRegistry.load_builtin().get(LLMRole.CREATIVE_WRITER).model_dump(mode="json")
    data["context"]["experimental_contexts"] = [262144]
    with pytest.raises(ValidationError):
        LLMProfileManifest.model_validate(data)


def test_switching_is_only_an_owner_gated_request() -> None:
    request = LLMProfileRegistry.load_builtin().request_use(
        LLMRole.CREATIVE_WRITER, reason="prefetch clip N+1 draft"
    )
    assert isinstance(request, ProfileUseRequest)
    assert request.requires_owner_authorization is True
    with pytest.raises(ValidationError):
        ProfileUseRequest(
            role=LLMRole.GENERAL, profile_key="x", exclusive_gpu_group="r9700",
            reason="r", requires_owner_authorization=False,
        )
