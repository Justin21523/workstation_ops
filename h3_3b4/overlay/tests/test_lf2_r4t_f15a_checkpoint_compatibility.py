"""LF2-R4T-F15-A: ProductionCommand checkpoint compatibility -- fail-closed
resume semantics. Pure unit tests of the compatibility module itself; the
integration test against the real F14-H stale-command shape lives in
test_lf2_r4t_f15a_recovery_integration.py."""

from __future__ import annotations

from h3_studio.production.checkpoint_compatibility import (
    COMPATIBLE,
    INCOMPATIBLE_SCHEMA_OR_CONTRACT,
    LEGACY_UNVERIFIABLE,
    STALE_CANONICAL_AUTHORITY,
    build_checkpoint_compatibility_stamp,
    evaluate_resume_compatibility,
)


def test_no_target_ever_resolved_is_trivially_compatible() -> None:
    """A command that failed before TARGET_RESOLVED has nothing canonical to
    go stale -- resuming it just retries target resolution fresh, exactly as
    it always has. Must never be blocked as LEGACY_UNVERIFIABLE."""
    result = evaluate_resume_compatibility(checkpoint_json={}, current_last_canonical_clip_id="c1")
    assert result.status == COMPATIBLE
    assert result.may_resume


def test_legacy_command_with_target_but_no_stamp_fails_closed() -> None:
    checkpoint = {"target": {"clip_id": "clip-1"}}
    result = evaluate_resume_compatibility(
        checkpoint_json=checkpoint, current_last_canonical_clip_id="c1"
    )
    assert result.status == LEGACY_UNVERIFIABLE
    assert not result.may_resume


def test_stamped_command_with_matching_canonical_authority_is_compatible() -> None:
    stamp = build_checkpoint_compatibility_stamp(
        last_canonical_clip_id="c1",
        target_clip_id="clip-13",
        target_beat_id="beat-1",
        workflow_profile_key="h3_continue_voicelock_22_22",
    )
    checkpoint = {"target": {"clip_id": "clip-13"}, "compatibility": stamp}
    result = evaluate_resume_compatibility(
        checkpoint_json=checkpoint, current_last_canonical_clip_id="c1"
    )
    assert result.status == COMPATIBLE
    assert result.may_resume


def test_stamped_command_with_drifted_canonical_authority_fails_closed() -> None:
    stamp = build_checkpoint_compatibility_stamp(
        last_canonical_clip_id="c1",
        target_clip_id="clip-13",
        target_beat_id="beat-1",
        workflow_profile_key="h3_continue_voicelock_22_22",
    )
    checkpoint = {"target": {"clip_id": "clip-13"}, "compatibility": stamp}
    # Between command creation and resume, a different Candidate was approved
    # elsewhere, moving the Episode's real canonical predecessor forward.
    result = evaluate_resume_compatibility(
        checkpoint_json=checkpoint, current_last_canonical_clip_id="c2-different"
    )
    assert result.status == STALE_CANONICAL_AUTHORITY
    assert not result.may_resume


def test_unknown_future_schema_version_is_refused_not_guessed() -> None:
    checkpoint = {
        "target": {"clip_id": "clip-13"},
        "compatibility": {"checkpoint_schema_version": 999, "expected_last_canonical_clip_id": "c1"},
    }
    result = evaluate_resume_compatibility(
        checkpoint_json=checkpoint, current_last_canonical_clip_id="c1"
    )
    assert result.status == INCOMPATIBLE_SCHEMA_OR_CONTRACT
    assert not result.may_resume


def test_compatible_command_never_false_blocked() -> None:
    """COMPATIBLE_COMMAND_FALSE_BLOCK_COUNT invariant: a freshly-stamped
    command whose canonical authority has NOT moved must always resume."""
    for _ in range(5):
        stamp = build_checkpoint_compatibility_stamp(
            last_canonical_clip_id="same-clip",
            target_clip_id="clip-x",
            target_beat_id="beat-x",
            workflow_profile_key="h3_start_voicelock",
        )
        checkpoint = {"target": {"clip_id": "clip-x"}, "compatibility": stamp}
        result = evaluate_resume_compatibility(
            checkpoint_json=checkpoint, current_last_canonical_clip_id="same-clip"
        )
        assert result.status == COMPATIBLE


def test_fingerprint_is_deterministic_same_semantic_contract_same_value() -> None:
    """Same semantic contract -> same fingerprint, always -- never a
    process/iteration-order-dependent value."""
    stamp_a = build_checkpoint_compatibility_stamp(
        last_canonical_clip_id="c1",
        target_clip_id="clip-1",
        target_beat_id="beat-1",
        workflow_profile_key="p1",
    )
    stamp_b = build_checkpoint_compatibility_stamp(
        last_canonical_clip_id="c1",
        target_clip_id="clip-1",
        target_beat_id="beat-1",
        workflow_profile_key="p1",
    )
    assert (
        stamp_a["informational_fingerprint"]["value"]
        == stamp_b["informational_fingerprint"]["value"]
    )


def test_fingerprint_is_informational_never_blocking() -> None:
    """A changed workflow_profile_key alone (captured only in the
    informational fingerprint, not in the blocking fields) must never block
    resume -- only expected_last_canonical_clip_id is a blocking field."""
    stamp = build_checkpoint_compatibility_stamp(
        last_canonical_clip_id="c1",
        target_clip_id="clip-1",
        target_beat_id="beat-1",
        workflow_profile_key="old_profile_key",
    )
    checkpoint = {"target": {"clip_id": "clip-1"}, "compatibility": stamp}
    result = evaluate_resume_compatibility(
        checkpoint_json=checkpoint, current_last_canonical_clip_id="c1"
    )
    assert result.status == COMPATIBLE
