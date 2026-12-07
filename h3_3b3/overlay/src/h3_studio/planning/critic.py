from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CriticIssue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    severity: Literal["INFO", "WARNING", "ERROR"]
    field_path: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    repair_suggestion: str = Field(min_length=1)


class ClipCritique(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    issues: tuple[CriticIssue, ...] = ()
    overall_risk: Literal["LOW", "MEDIUM", "HIGH"]
