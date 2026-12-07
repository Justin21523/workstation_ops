# backend/src/h3_studio/integrations/llm/profile_manifest.py
"""Declarative LLM role profiles (P11).

These manifests only DESCRIBE a role's model, runtime and capabilities. They do
not start, stop or switch anything. Exclusive use of the R9700 is enforced by
the external Manager/Owner process; Studio can only emit a ``ProfileUseRequest``.
"""

from __future__ import annotations

import json
from enum import StrEnum
from importlib.resources import files
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LLMRole(StrEnum):
    CREATIVE_WRITER = "CREATIVE_WRITER"
    DIRECTOR_PLANNER = "DIRECTOR_PLANNER"
    CODING_AGENT = "CODING_AGENT"
    GENERAL = "GENERAL"


class ProfileStatus(StrEnum):
    # Metadata/files verified on disk, never loaded on a GPU by Studio.
    ASSET_VERIFIED = "ASSET_VERIFIED"
    # Declared by the owner; asset or runtime not verified by this manifest.
    DECLARED = "DECLARED"


class ModelAsset(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str = Field(min_length=1)
    additional_shards: tuple[str, ...] = ()
    size_bytes: int | None = Field(default=None, gt=0)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    source_repo: str | None = None
    source_revision: str | None = None


class PromptFormat(BaseModel):
    """Taken from GGUF metadata / runtime evidence, never assumed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    gguf_architecture: str | None = None
    tokenizer_pre: str | None = None
    chat_template_source: Literal["GGUF_EMBEDDED", "RUNTIME_DEFAULT", "UNKNOWN"] = "UNKNOWN"
    eos_token: str | None = None
    stop_strings: tuple[str, ...] = ()


class ContextPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    declared_model_context: int | None = Field(default=None, gt=0)
    # Context sizes that have been validated on real hardware. Empty means none.
    validated_contexts: tuple[int, ...] = ()
    planned_contexts: tuple[int, ...] = ()
    experimental_contexts: tuple[int, ...] = ()


class StructuredOutputSupport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    json_schema_grammar: Literal["UNTESTED", "SUPPORTED", "UNRELIABLE"] = "UNTESTED"
    # Fall back to deterministic compiler + bounded repair when not SUPPORTED.
    draft_only_when_unreliable: bool = True


class LLMProfileManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    role: LLMRole
    profile_key: str = Field(min_length=1, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    status: ProfileStatus
    model: ModelAsset
    runtime_family: Literal["llama.cpp-vulkan", "llama.cpp-hip", "strata", "unspecified"]
    endpoint_ownership: Literal["EXTERNAL"] = "EXTERNAL"
    # Devices sharing a group can run only one primary profile at a time. This is
    # a declaration consumed by the Manager; Studio does not enforce it.
    exclusive_gpu_group: str = "r9700"
    prompt_format: PromptFormat = PromptFormat()
    context: ContextPlan = ContextPlan()
    structured_output: StructuredOutputSupport = StructuredOutputSupport()
    generation_defaults: dict[str, Any] = Field(default_factory=dict)
    # Studio-side capability allowlist for what this role's output may touch.
    allowed_outputs: tuple[str, ...] = ()
    notes: str = ""

    @model_validator(mode="after")
    def _check(self) -> LLMProfileManifest:
        if self.status is ProfileStatus.ASSET_VERIFIED and (
            self.model.sha256 is None or self.model.size_bytes is None
        ):
            raise ValueError("ASSET_VERIFIED requires model sha256 and size_bytes")
        if (
            self.context.declared_model_context
            and any(
                c > self.context.declared_model_context
                for c in self.context.validated_contexts
                + self.context.planned_contexts
                + self.context.experimental_contexts
            )
        ):
            raise ValueError("context exceeds declared model context")
        forbidden = {"canonical_write", "raw_db", "shell", "gpu_process_control", "comfyui_prompt"}
        if forbidden.intersection(self.allowed_outputs):
            raise ValueError("LLM role may not be granted authority outputs")
        return self


class ProfileUseRequest(BaseModel):
    """A request, never an action. The Manager/Owner decides whether to honor it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    role: LLMRole
    profile_key: str
    exclusive_gpu_group: str
    reason: str = Field(min_length=1)
    requires_owner_authorization: Literal[True] = True


class LLMProfileRegistry:
    def __init__(self, manifests: dict[LLMRole, LLMProfileManifest]) -> None:
        self._manifests = manifests

    @classmethod
    def load_builtin(cls) -> LLMProfileRegistry:
        root = files("h3_studio.resources.llm_profiles")
        manifests: dict[LLMRole, LLMProfileManifest] = {}
        for resource in sorted(root.iterdir(), key=lambda item: item.name):
            if not resource.name.endswith(".json"):
                continue
            manifest = LLMProfileManifest.model_validate(
                json.loads(resource.read_text(encoding="utf-8"))
            )
            if manifest.role in manifests:
                raise ValueError(f"duplicate LLM role: {manifest.role}")
            manifests[manifest.role] = manifest
        return cls(manifests)

    def get(self, role: LLMRole) -> LLMProfileManifest:
        return self._manifests[role]

    def all(self) -> tuple[LLMProfileManifest, ...]:
        return tuple(self._manifests[r] for r in sorted(self._manifests))

    def request_use(self, role: LLMRole, *, reason: str) -> ProfileUseRequest:
        manifest = self.get(role)
        return ProfileUseRequest(
            role=role,
            profile_key=manifest.profile_key,
            exclusive_gpu_group=manifest.exclusive_gpu_group,
            reason=reason,
        )
