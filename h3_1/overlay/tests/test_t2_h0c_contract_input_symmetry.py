"""T2-H0C -- the SPEAKER_FIX_5CTX retry path (api/routes/overrides.py)
previously built its CandidateGenerationRequest with NO
production_contract_json/quality_gate_json at all -- unlike REROLL,
which always carried the parent's contract snapshot forward. That meant
a SPEAKER_FIX_5CTX Candidate silently skipped
production/candidate_generation.py's strict contract-evaluation branch
entirely (the branch is gated on `if request.production_contract_json:`,
and an omitted field is falsy), regardless of what the parent's own real
prior evaluation actually found.

Fixed by extracting the parent-derived contract input into one shared
pair of functions (production_contract_input_from_parent /
quality_gate_json_from_parent) reused by BOTH REROLL and SPEAKER_FIX_5CTX
-- both are the same "frozen parent creative identity" retry shape, so
both should derive contract input the same way, from the same source,
rather than one deriving it and the other supplying nothing.
"""

from __future__ import annotations

from h3_studio.db.models import Candidate
from h3_studio.production.candidate_retry import (
    production_contract_input_from_parent,
    quality_gate_json_from_parent,
)


def _parent(**overrides: object) -> Candidate:
    defaults: dict[str, object] = {
        "candidate_number": 1,
        "production_contract_snapshot_json": None,
        "qc_review_json": None,
    }
    defaults.update(overrides)
    return Candidate(**defaults)  # type: ignore[arg-type]


def test_production_contract_input_from_parent_reuses_the_real_snapshot() -> None:
    snapshot = {"scope": {"act_id": "a1"}, "story_authority": {"valid": True}}
    parent = _parent(production_contract_snapshot_json=snapshot)

    result = production_contract_input_from_parent(parent)

    assert result == snapshot
    # Top-level dict must be a copy (matching the existing reroll
    # behavior this function was extracted from), not the same mutable
    # object the ORM row holds.
    result["new_top_level_key"] = "added"
    assert "new_top_level_key" not in parent.production_contract_snapshot_json


def test_production_contract_input_from_parent_handles_never_evaluated_parent() -> None:
    """A parent that itself was never strictly evaluated (None) yields an
    empty dict, not a crash -- the caller (candidate_generation.py) then
    fails closed on that empty authority itself, exactly like any other
    caller with genuinely missing evidence."""
    parent = _parent(production_contract_snapshot_json=None)
    assert production_contract_input_from_parent(parent) == {}


def test_quality_gate_json_from_parent_reuses_the_real_qc_review() -> None:
    qc_review = {"passed": True, "h3_execution_prompt_sha256": "abc123"}
    parent = _parent(qc_review_json=qc_review)

    result = quality_gate_json_from_parent(parent)

    assert result == qc_review
    result["passed"] = False
    assert parent.qc_review_json["passed"] is True


def test_speaker_fix_5ctx_route_uses_the_same_shared_helpers_reroll_uses() -> None:
    """Wiring proof: the SPEAKER_FIX_5CTX branch in api/routes/overrides.py
    must source its production_contract_json/quality_gate_json from the
    same shared helpers production/candidate_retry.py's REROLL path uses
    -- not reimplement its own (risking future drift) and not omit them
    (the actual historical bug)."""
    import inspect

    from h3_studio.api.routes import overrides

    source = inspect.getsource(overrides.create_candidate_override)
    assert "production_contract_input_from_parent(parent)" in source
    assert "quality_gate_json_from_parent(parent)" in source
