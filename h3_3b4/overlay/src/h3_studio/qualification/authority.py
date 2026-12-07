"""Typed authority for real-H3 continuation predecessors.

Qualification fixtures historically represented CONTINUE predecessors with an
in-memory synthetic Candidate.  That is useful for zero-H3 structural tests,
but it cannot be used as media authority for a real continuation.  This module
keeps the missing real-predecessor contract explicit without adding any
qualification-specific behavior to production runtime code.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

from h3_studio.domain.enums import WorkflowMode, WorkflowRole


class SeedScopePolicy(StrEnum):
    """Scope in which a qualification seed is consumed."""

    CASE_SEED_SET_SCOPED_PER_CLIP = "CASE_SEED_SET_SCOPED_PER_CLIP"


class RealPredecessorAuthority(BaseModel):
    """Complete, reproducible authority for a real START predecessor Clip."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    required: bool = True
    workflow_role: WorkflowRole = WorkflowRole.START
    workflow_mode: WorkflowMode = WorkflowMode.START
    scene_relationship: str = Field(min_length=1)
    character_pattern: str = Field(min_length=1)
    dialogue_mode: str = Field(min_length=1)
    camera_authority: str = Field(min_length=1)
    target_camera_authority: str = Field(min_length=1)
    ending_requirement: str = Field(min_length=1)
    primary_seed: PositiveInt
    reserve_seeds: tuple[PositiveInt, ...]
    seed_policy: SeedScopePolicy
    human_review_required: bool = True
    load_latent_count: int = Field(default=0, ge=0)
    save_latent_count: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def _validate_start_semantics(self) -> RealPredecessorAuthority:
        if not self.required:
            return self
        if self.workflow_role is not WorkflowRole.START:
            raise ValueError("real predecessor must use START workflow role")
        if self.workflow_mode is not WorkflowMode.START:
            raise ValueError("real predecessor must use START workflow mode")
        if self.dialogue_mode != "NO_DIALOGUE":
            raise ValueError("real predecessor dialogue_mode must be NO_DIALOGUE")
        if self.load_latent_count != 0 or self.save_latent_count != 1:
            raise ValueError("real predecessor must use LOAD=0 and SAVE=1")
        if self.camera_authority == self.target_camera_authority:
            raise ValueError("predecessor and target camera authority must differ")
        return self


def validate_real_predecessor_authority(
    authority: RealPredecessorAuthority | None,
    *,
    case_id: str,
    target_primary_seed: int,
    target_reserve_seeds: Iterable[int],
) -> RealPredecessorAuthority:
    """Fail closed unless a continuation case has complete predecessor authority.

    Seed values are intentionally compared as values only; the policy states
    that predecessor and target consume independent per-Clip scopes.
    """

    if authority is None or not authority.required:
        raise ValueError(f"{case_id} requires real predecessor authority")
    target_reserves = tuple(target_reserve_seeds)
    if authority.primary_seed != target_primary_seed:
        raise ValueError(
            f"{case_id} predecessor primary seed must match the case seed set"
        )
    if tuple(authority.reserve_seeds) != target_reserves:
        raise ValueError(
            f"{case_id} predecessor reserve seeds must match the case seed set"
        )
    if authority.seed_policy is not SeedScopePolicy.CASE_SEED_SET_SCOPED_PER_CLIP:
        raise ValueError(f"{case_id} has unsupported predecessor seed policy")
    return authority


__all__ = [
    "RealPredecessorAuthority",
    "SeedScopePolicy",
    "validate_real_predecessor_authority",
]
