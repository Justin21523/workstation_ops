# backend/src/h3_studio/domain/state_machine.py
from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from typing import TypeVar

from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ProductionStatus,
    RenderJobStatus,
)

StateT = TypeVar("StateT", bound=Enum)


class InvalidStateTransition(ValueError):
    def __init__(self, current: Enum, target: Enum) -> None:
        super().__init__(f"illegal state transition: {current.value} -> {target.value}")
        self.current = current
        self.target = target


CLIP_TRANSITIONS: Mapping[ClipStatus, frozenset[ClipStatus]] = {
    ClipStatus.PLANNED: frozenset({ClipStatus.PROMPT_READY, ClipStatus.BLOCKED}),
    ClipStatus.PROMPT_READY: frozenset(
        {ClipStatus.GENERATING, ClipStatus.REVIEW_PENDING, ClipStatus.BLOCKED}
    ),
    ClipStatus.GENERATING: frozenset(
        {ClipStatus.REVIEW_PENDING, ClipStatus.PROMPT_READY, ClipStatus.BLOCKED}
    ),
    ClipStatus.REVIEW_PENDING: frozenset(
        {
            ClipStatus.ACCEPTED,
            ClipStatus.GENERATING,
            ClipStatus.PROMPT_READY,
            ClipStatus.BLOCKED,
        }
    ),
    ClipStatus.ACCEPTED: frozenset(),
    ClipStatus.BLOCKED: frozenset({ClipStatus.PLANNED, ClipStatus.PROMPT_READY}),
}

CANDIDATE_TRANSITIONS: Mapping[CandidateStatus, frozenset[CandidateStatus]] = {
    CandidateStatus.PLANNED: frozenset({CandidateStatus.PREPARED, CandidateStatus.ABORTED}),
    CandidateStatus.PREPARED: frozenset({CandidateStatus.QUEUED, CandidateStatus.ABORTED}),
    CandidateStatus.QUEUED: frozenset(
        {CandidateStatus.GENERATING, CandidateStatus.FAILED, CandidateStatus.ABORTED}
    ),
    CandidateStatus.GENERATING: frozenset(
        {CandidateStatus.RENDERED, CandidateStatus.FAILED, CandidateStatus.ABORTED}
    ),
    CandidateStatus.RENDERED: frozenset({CandidateStatus.REVIEW_PENDING, CandidateStatus.FAILED}),
    CandidateStatus.REVIEW_PENDING: frozenset({CandidateStatus.APPROVED, CandidateStatus.REJECTED}),
    CandidateStatus.APPROVED: frozenset(),
    CandidateStatus.REJECTED: frozenset({CandidateStatus.REVIEW_PENDING}),
    CandidateStatus.FAILED: frozenset(),
    CandidateStatus.ABORTED: frozenset(),
}

PRODUCTION_TRANSITIONS: Mapping[ProductionStatus, frozenset[ProductionStatus]] = {
    ProductionStatus.IDLE: frozenset(
        {ProductionStatus.PLANNING, ProductionStatus.PAUSED, ProductionStatus.COMPLETE}
    ),
    ProductionStatus.PLANNING: frozenset(
        {ProductionStatus.PROMPT_VALIDATION, ProductionStatus.PAUSED, ProductionStatus.ERROR}
    ),
    ProductionStatus.PROMPT_VALIDATION: frozenset(
        {ProductionStatus.READY_TO_RENDER, ProductionStatus.PAUSED, ProductionStatus.ERROR}
    ),
    ProductionStatus.READY_TO_RENDER: frozenset(
        {ProductionStatus.QUEUED, ProductionStatus.PLANNING, ProductionStatus.PAUSED}
    ),
    ProductionStatus.QUEUED: frozenset(
        {ProductionStatus.GENERATING, ProductionStatus.PAUSED, ProductionStatus.ERROR}
    ),
    ProductionStatus.GENERATING: frozenset(
        {ProductionStatus.RENDER_COMPLETE, ProductionStatus.PAUSED, ProductionStatus.ERROR}
    ),
    ProductionStatus.RENDER_COMPLETE: frozenset(
        {ProductionStatus.REVIEW_PENDING, ProductionStatus.ERROR}
    ),
    ProductionStatus.REVIEW_PENDING: frozenset(
        {
            ProductionStatus.APPROVING,
            ProductionStatus.REJECTED,
            ProductionStatus.PAUSED,
        }
    ),
    ProductionStatus.APPROVING: frozenset(
        {ProductionStatus.IDLE, ProductionStatus.COMPLETE, ProductionStatus.ERROR}
    ),
    ProductionStatus.REJECTED: frozenset({ProductionStatus.RETRYING, ProductionStatus.PAUSED}),
    ProductionStatus.RETRYING: frozenset(
        {
            ProductionStatus.READY_TO_RENDER,
            ProductionStatus.PLANNING,
            ProductionStatus.PAUSED,
            ProductionStatus.ERROR,
        }
    ),
    ProductionStatus.PAUSED: frozenset(
        {
            ProductionStatus.IDLE,
            ProductionStatus.PLANNING,
            ProductionStatus.READY_TO_RENDER,
            ProductionStatus.QUEUED,
            ProductionStatus.GENERATING,
            ProductionStatus.REVIEW_PENDING,
            ProductionStatus.RETRYING,
            ProductionStatus.ERROR,
        }
    ),
    ProductionStatus.ERROR: frozenset(
        {
            ProductionStatus.IDLE,
            ProductionStatus.PLANNING,
            ProductionStatus.READY_TO_RENDER,
            ProductionStatus.RETRYING,
            ProductionStatus.PAUSED,
        }
    ),
    ProductionStatus.COMPLETE: frozenset(),
}

RENDER_JOB_TRANSITIONS: Mapping[RenderJobStatus, frozenset[RenderJobStatus]] = {
    RenderJobStatus.CREATED: frozenset({RenderJobStatus.QUEUED, RenderJobStatus.CANCELLED}),
    RenderJobStatus.QUEUED: frozenset(
        {
            RenderJobStatus.SUBMITTED,
            RenderJobStatus.FAILED,
            RenderJobStatus.CANCEL_REQUESTED,
            RenderJobStatus.CANCELLED,
        }
    ),
    RenderJobStatus.SUBMITTED: frozenset(
        {
            RenderJobStatus.RUNNING,
            RenderJobStatus.SUCCEEDED,
            RenderJobStatus.FAILED,
            RenderJobStatus.CANCEL_REQUESTED,
            RenderJobStatus.INTERRUPTED,
        }
    ),
    RenderJobStatus.RUNNING: frozenset(
        {
            RenderJobStatus.SUCCEEDED,
            RenderJobStatus.FAILED,
            RenderJobStatus.CANCEL_REQUESTED,
            RenderJobStatus.INTERRUPTED,
        }
    ),
    RenderJobStatus.CANCEL_REQUESTED: frozenset(
        {
            RenderJobStatus.CANCELLED,
            RenderJobStatus.SUCCEEDED,
            RenderJobStatus.FAILED,
            RenderJobStatus.INTERRUPTED,
        }
    ),
    RenderJobStatus.INTERRUPTED: frozenset(
        {
            RenderJobStatus.QUEUED,
            RenderJobStatus.SUBMITTED,
            RenderJobStatus.RUNNING,
            RenderJobStatus.FAILED,
            RenderJobStatus.CANCELLED,
        }
    ),
    RenderJobStatus.SUCCEEDED: frozenset(),
    RenderJobStatus.FAILED: frozenset(),
    RenderJobStatus.CANCELLED: frozenset(),
}


def assert_transition(
    current: StateT,
    target: StateT,
    transitions: Mapping[StateT, frozenset[StateT]],
) -> None:
    if target not in transitions.get(current, frozenset()):
        raise InvalidStateTransition(current, target)


def assert_clip_transition(current: ClipStatus, target: ClipStatus) -> None:
    assert_transition(current, target, CLIP_TRANSITIONS)


def assert_candidate_transition(current: CandidateStatus, target: CandidateStatus) -> None:
    assert_transition(current, target, CANDIDATE_TRANSITIONS)


def assert_production_transition(current: ProductionStatus, target: ProductionStatus) -> None:
    assert_transition(current, target, PRODUCTION_TRANSITIONS)


def assert_render_job_transition(current: RenderJobStatus, target: RenderJobStatus) -> None:
    assert_transition(current, target, RENDER_JOB_TRANSITIONS)
