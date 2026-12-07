"""Regression coverage for safe continuation-authority reconciliation."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Act,
    Beat,
    Candidate,
    Clip,
    Episode,
    Project,
    Scene,
    WorkflowProfile,
)
from h3_studio.domain.enums import CandidateStatus, ClipStatus, WorkflowMode
from h3_studio.production.dialogue_continuation import (
    DialogueContinuationError,
    advance_continuation_after_approval,
    current_continuation_segment,
    materialize_dialogue_continuation,
    materialize_next_continuation_clip,
)
from h3_studio.production.speech_contract import DialogueSegment, DialogueSplitPlan


def _seed_context(
    session: Session, *, slug: str, existing: bool = False
) -> tuple[Clip, object, WorkflowProfile, Clip | None]:
    project = Project(name=slug, slug=slug)
    session.add(project)
    session.flush()
    episode = Episode(project_id=project.id, episode_number=1, title=slug, target_runtime_sec=600.0)
    session.add(episode)
    session.flush()
    act = Act(episode_id=episode.id, sequence_number=1, title="Act")
    session.add(act)
    session.flush()
    scene = Scene(act_id=act.id, sequence_number=1, title="Scene")
    session.add(scene)
    session.flush()
    beat = Beat(
        scene_id=scene.id,
        sequence_number=1,
        title="Beat",
        objective="Continue",
        exit_condition="Complete",
        min_clip_budget=1,
        target_clip_budget=3,
        max_clip_budget=5,
    )
    profile = WorkflowProfile(
        project_id=project.id,
        key=f"continue-{slug}",
        display_name="Continue",
        backend_key="continue",
        mode=WorkflowMode.CONTINUE,
        is_active=True,
        version=1,
        capabilities_json={"supports_continue": True},
    )
    session.add_all((beat, profile))
    session.flush()
    previous = Clip(
        episode_id=episode.id,
        act_id=act.id,
        scene_id=scene.id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        purpose="First continuation segment",
    )
    session.add(previous)
    session.flush()
    approved = Candidate(
        clip_id=previous.id,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        seed=1,
        workflow_profile_id=profile.id,
        workflow_profile_version=1,
        final_prompt="first segment",
        latent_path="first.safetensors",
        clip_spec_json={
            "bindings": [
                {
                    "speaker_key": "s1",
                    "subject_index": 1,
                    "character_label": "Speaker",
                    "picture_slot_indexes": [1],
                    "audio_slot_index": 1,
                }
            ]
        },
        output_metadata_json={},
        qc_review_json={},
        execution_snapshot_json={},
    )
    session.add(approved)
    session.flush()
    previous.canonical_candidate_id = approved.id
    split = DialogueSplitPlan.from_segments(
        source_text="First. Second.",
        effective_new_footage_sec=4.0,
        segments=(
            DialogueSegment(
                continuation_id="cont-" + slug,
                source_turn_order=1,
                segment_index=1,
                segment_count=2,
                speaker_key="s1",
                text="First.",
                is_final=False,
                estimated_speech_sec=2.0,
            ),
            DialogueSegment(
                continuation_id="cont-" + slug,
                source_turn_order=1,
                segment_index=2,
                segment_count=2,
                speaker_key="s1",
                text="Second.",
                is_final=True,
                estimated_speech_sec=2.0,
            ),
        ),
    )
    plan = materialize_dialogue_continuation(
        session,
        project_id=project.id,
        episode_id=episode.id,
        beat_id=beat.id,
        dramatic_unit_id="unit-" + slug,
        split_plan=split,
        accepted_clip_count=1,
        beat_max_clip_budget=5,
    )
    first_segment = current_continuation_segment(session, plan)
    first_segment.clip_id = previous.id
    segment = advance_continuation_after_approval(
        session, plan, segment=first_segment, candidate_id=approved.id
    )
    assert segment is not None
    destination = None
    if existing:
        destination = Clip(
            episode_id=episode.id,
            act_id=act.id,
            scene_id=scene.id,
            beat_id=beat.id,
            clip_index=2,
            status=ClipStatus.PROMPT_READY,
            previous_canonical_clip_id=previous.id,
            purpose="Existing continuation target",
            expected_ending_state_json={},
            planning_snapshot_json=None,
        )
        session.add(destination)
        session.flush()
    return previous, segment, profile, destination


def _clip_count(session: Session, clip: Clip) -> int:
    return int(
        session.scalar(
            select(func.count()).select_from(Clip).where(Clip.episode_id == clip.episode_id)
        )
        or 0
    )


def _snapshot_without_continuation_identity(snapshot: dict[str, object] | None) -> dict[str, object]:
    assert snapshot is not None
    normalized = dict(snapshot)
    normalized["continuation_id"] = "<continuation>"
    for key in ("dialogue_continuation",):
        payload = normalized.get(key)
        if isinstance(payload, dict):
            normalized[key] = {**payload, "continuation_id": "<continuation>"}
    turns = normalized.get("dialogue_continuation_turns")
    if isinstance(turns, list):
        normalized["dialogue_continuation_turns"] = [
            {**turn, "continuation_id": "<continuation>"} if isinstance(turn, dict) else turn
            for turn in turns
        ]
    return normalized


def test_reconciles_incomplete_existing_clip_without_duplicate(session: Session) -> None:
    previous, segment, _profile, existing = _seed_context(
        session, slug="reconcile-incomplete", existing=True
    )
    assert existing is not None
    count_before = _clip_count(session, existing)

    reconciled = materialize_next_continuation_clip(session, current_clip=previous, segment=segment)

    assert reconciled.id == existing.id
    assert _clip_count(session, existing) == count_before == 2
    assert segment.clip_id == existing.id
    assert reconciled.expected_ending_state_json
    assert reconciled.planning_snapshot_json
    assert reconciled.expected_first_speaker == "s1"
    assert reconciled.expected_last_speaker == "s1"
    assert reconciled.act_id == previous.act_id
    assert reconciled.scene_id == previous.scene_id
    assert reconciled.beat_id == previous.beat_id
    assert reconciled.previous_canonical_clip_id == previous.id


def test_new_clip_and_reconciled_clip_have_equivalent_authority(session: Session) -> None:
    previous_new, segment_new, _profile_new, _ = _seed_context(session, slug="authority-new")
    new_clip = materialize_next_continuation_clip(session, current_clip=previous_new, segment=segment_new)
    previous_existing, segment_existing, _profile_existing, existing = _seed_context(
        session, slug="authority-existing", existing=True
    )
    assert existing is not None
    reconciled = materialize_next_continuation_clip(session, current_clip=previous_existing, segment=segment_existing)

    assert reconciled.expected_ending_state_json == new_clip.expected_ending_state_json
    assert _snapshot_without_continuation_identity(
        reconciled.planning_snapshot_json
    ) == _snapshot_without_continuation_identity(new_clip.planning_snapshot_json)
    assert (reconciled.expected_first_speaker, reconciled.expected_last_speaker) == (
        new_clip.expected_first_speaker,
        new_clip.expected_last_speaker,
    )


def test_complete_existing_clip_is_idempotent(session: Session) -> None:
    previous, segment, _profile, existing = _seed_context(session, slug="idempotent", existing=True)
    assert existing is not None
    first = materialize_next_continuation_clip(session, current_clip=previous, segment=segment)
    snapshot = dict(first.planning_snapshot_json or {})
    ending = dict(first.expected_ending_state_json)

    second = materialize_next_continuation_clip(session, current_clip=previous, segment=segment)

    assert second.id == existing.id
    assert second.planning_snapshot_json == snapshot
    assert second.expected_ending_state_json == ending
    assert _clip_count(session, existing) == 2


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("expected_ending_state_json", {"conflict": True}, "DIALOGUE_CONTINUATION_AUTHORITY_CONFLICT"),
        ("status", ClipStatus.ACCEPTED, "DIALOGUE_CONTINUATION_RECONCILIATION_COMPLETED_TARGET"),
    ],
)
def test_existing_target_conflicts_and_completed_status_fail_closed(
    session: Session, field: str, value: object, code: str
) -> None:
    previous, segment, _profile, existing = _seed_context(session, slug="fail-" + field, existing=True)
    assert existing is not None
    setattr(existing, field, value)
    with pytest.raises(DialogueContinuationError, match=code):
        materialize_next_continuation_clip(session, current_clip=previous, segment=segment)
    assert existing.expected_ending_state_json == (value if field == "expected_ending_state_json" else {})
    assert existing.planning_snapshot_json is None


def test_canonicalized_or_candidate_history_target_fails_closed(session: Session) -> None:
    previous, segment, profile, existing = _seed_context(session, slug="history", existing=True)
    assert existing is not None
    existing.canonical_candidate_id = previous.canonical_candidate_id
    with pytest.raises(
        DialogueContinuationError, match="DIALOGUE_CONTINUATION_RECONCILIATION_COMPLETED_TARGET"
    ):
        materialize_next_continuation_clip(session, current_clip=previous, segment=segment)
    existing.canonical_candidate_id = None
    candidate = Candidate(
        clip_id=existing.id,
        candidate_number=1,
        status=CandidateStatus.PREPARED,
        seed=2,
        workflow_profile_id=profile.id,
        workflow_profile_version=1,
        final_prompt="target",
        clip_spec_json={},
        output_metadata_json={},
        qc_review_json={},
        execution_snapshot_json={},
    )
    session.add(candidate)
    session.flush()
    with pytest.raises(
        DialogueContinuationError, match="DIALOGUE_CONTINUATION_RECONCILIATION_HAS_CANDIDATE_HISTORY"
    ):
        materialize_next_continuation_clip(session, current_clip=previous, segment=segment)
    assert existing.expected_ending_state_json == {}
    assert existing.planning_snapshot_json is None


def test_segment_link_and_story_position_conflicts_fail_closed(session: Session) -> None:
    previous, segment, _profile, existing = _seed_context(session, slug="link-conflict", existing=True)
    assert existing is not None
    other = Clip(
        episode_id=previous.episode_id,
        act_id=previous.act_id,
        scene_id=previous.scene_id,
        beat_id=previous.beat_id,
        clip_index=3,
        status=ClipStatus.PROMPT_READY,
    )
    session.add(other)
    session.flush()
    segment.clip_id = other.id
    with pytest.raises(DialogueContinuationError, match="DIALOGUE_CONTINUATION_SEGMENT_ALREADY_LINKED"):
        materialize_next_continuation_clip(session, current_clip=previous, segment=segment)
    segment.clip_id = None
    existing.beat_id = other.beat_id
    # Use a deliberate incompatible null story position; it cannot be the predecessor's beat.
    existing.beat_id = None
    with pytest.raises(DialogueContinuationError, match="DIALOGUE_CONTINUATION_STORY_POSITION_MISMATCH"):
        materialize_next_continuation_clip(session, current_clip=previous, segment=segment)
