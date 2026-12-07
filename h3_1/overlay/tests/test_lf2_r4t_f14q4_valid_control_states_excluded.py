"""LF2-R4T-F14-Q4 sec.24/26 -- Q3's valid runtime/pacing control states must
never be counted as failures or fed into ProductionFailureCode/FailureOrigin/
routing. Confirmation only -- these are already correctly excluded; this
locks the behavior in with tests.
"""

from __future__ import annotations

import pytest

from h3_studio.domain.enums import ProductionFailureCode
from h3_studio.production.failure_router import (
    base_failure_origin_for_code,
    resolve_failure_origin,
)
from h3_studio.story.authority_service import RuntimeAuthorityContractViolation


def test_runtime_authority_contract_violation_is_not_a_production_failure_code() -> None:
    """A plain caller-contract ValueError -- never a ProductionFailureCode."""
    assert issubclass(RuntimeAuthorityContractViolation, ValueError)
    for code in ProductionFailureCode:
        assert "RuntimeAuthorityContractViolation" not in code.value


def test_runtime_first_codes_are_not_production_failure_codes() -> None:
    """BeatExecutionPlan.codes entries (RUNTIME_FIRST_EPISODE_INFEASIBLE,
    RUNTIME_FIRST_EXIT_BLOCKED_BY_ACTIVE_CONTINUATION, etc.) live entirely
    in the pacing-authority layer -- none of them are a real
    ProductionFailureCode value, and none can be resolved through the
    failure-attribution system."""
    runtime_first_codes = (
        "RUNTIME_FIRST_EPISODE_INFEASIBLE",
        "RUNTIME_FIRST_EXIT_BLOCKED_BY_ACTIVE_CONTINUATION",
        "RUNTIME_FIRST_EXIT_ELIGIBLE",
        "RUNTIME_FIRST_EXTENSION_NEEDED",
        "RUNTIME_FIRST_CONTINUE",
    )
    known_codes = {code.value for code in ProductionFailureCode}
    for code in runtime_first_codes:
        assert code not in known_codes
        assert base_failure_origin_for_code(code) is None
        origin, _basis = resolve_failure_origin(code)
        assert origin is None


def test_dialogue_continuation_required_is_not_a_failure_code() -> None:
    """DIALOGUE_CONTINUATION_REQUIRED (D1's reactive over-budget trigger) is
    a valid production-control status, never a failure."""
    known_codes = {code.value for code in ProductionFailureCode}
    assert "DIALOGUE_CONTINUATION_REQUIRED" not in known_codes


@pytest.mark.parametrize(
    "valid_state",
    [
        "EXTENSION_NEEDED",
        "NO_DIALOGUE",
        "DIALOGUE_CONTINUATION_REQUIRED",
        "RUNTIME_FIRST_EXIT_BLOCKED_BY_ACTIVE_CONTINUATION",
    ],
)
def test_valid_control_states_never_resolve_to_a_failure_origin(valid_state: str) -> None:
    origin, _basis = resolve_failure_origin(valid_state)
    assert origin is None
