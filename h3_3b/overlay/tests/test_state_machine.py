from itertools import pairwise

import pytest

from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ProductionStatus,
    RenderJobStatus,
)
from h3_studio.domain.state_machine import (
    InvalidStateTransition,
    assert_candidate_transition,
    assert_clip_transition,
    assert_production_transition,
    assert_render_job_transition,
)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (ClipStatus.PLANNED, ClipStatus.PROMPT_READY),
        (ClipStatus.GENERATING, ClipStatus.REVIEW_PENDING),
        (ClipStatus.REVIEW_PENDING, ClipStatus.ACCEPTED),
        (ClipStatus.REVIEW_PENDING, ClipStatus.GENERATING),
    ],
)
def test_legal_clip_transitions(current: ClipStatus, target: ClipStatus) -> None:
    assert_clip_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (ClipStatus.PLANNED, ClipStatus.ACCEPTED),
        (ClipStatus.ACCEPTED, ClipStatus.GENERATING),
        (ClipStatus.PLANNED, ClipStatus.PLANNED),
    ],
)
def test_illegal_clip_transitions(current: ClipStatus, target: ClipStatus) -> None:
    with pytest.raises(InvalidStateTransition):
        assert_clip_transition(current, target)


def test_candidate_terminal_states_cannot_transition() -> None:
    for current in (
        CandidateStatus.APPROVED,
        CandidateStatus.REJECTED,
        CandidateStatus.FAILED,
        CandidateStatus.ABORTED,
    ):
        with pytest.raises(InvalidStateTransition):
            assert_candidate_transition(current, CandidateStatus.QUEUED)


def test_interrupted_render_can_reattach() -> None:
    assert_render_job_transition(RenderJobStatus.INTERRUPTED, RenderJobStatus.RUNNING)


def test_production_happy_path_and_complete_is_terminal() -> None:
    path = (
        ProductionStatus.IDLE,
        ProductionStatus.PLANNING,
        ProductionStatus.PROMPT_VALIDATION,
        ProductionStatus.READY_TO_RENDER,
        ProductionStatus.QUEUED,
        ProductionStatus.GENERATING,
        ProductionStatus.RENDER_COMPLETE,
        ProductionStatus.REVIEW_PENDING,
        ProductionStatus.APPROVING,
        ProductionStatus.COMPLETE,
    )
    for current, target in pairwise(path):
        assert_production_transition(current, target)

    with pytest.raises(InvalidStateTransition):
        assert_production_transition(ProductionStatus.COMPLETE, ProductionStatus.IDLE)
