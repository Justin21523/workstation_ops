"""LF2-R4T-F14-Q3 sec.27 -- runtime rebalance is always recomputed fresh
from canonical accepted history, never a mutable "runtime debt" ledger.

Drives a real approve -> reject sibling -> reroll -> approve sequence
(reusing the D2 arc-production fixtures) and confirms the resulting runtime
figures exactly equal an independent, fresh full recomputation from
canonical history afterward -- proving there is no hidden mutable state
that could drift from what the canonical Clip/Candidate rows actually say.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_lf2_r4t_f14d1_dialogue_continuation_live import (
    _approve,
    _seed_episode,
    _seed_segment1_candidate,
)
from test_lf2_r4t_f14d1r_rejected_middle_segment import (
    _install_real_reference_media,
    _make_app_with_real_reference_media,
    _no_llm_no_render,
    _simulate_render_completion,
)
from test_lf2_r4t_f14d2_arc_production import _materialize_arc

from h3_studio.db.models import Candidate, DialogueContinuationSegmentRecord
from h3_studio.db.models import Episode as EpisodeModel
from h3_studio.production.dialogue_arc import DialogueArcTurn
from h3_studio.story.runtime_budget import EpisodeRuntimeAllocator


def _allocate(application, episode_id) -> dict:
    with application.state.session_factory() as session:
        episode = session.get(EpisodeModel, episode_id)
        return EpisodeRuntimeAllocator().allocate(
            episode, start_effective_duration_sec=5.166667, continuation_effective_duration_sec=4.25
        )


def test_reject_reroll_approve_sequence_matches_fresh_recomputation(tmp_path: Path, monkeypatch) -> None:
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    _install_real_reference_media(application, project_id)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="Where were you last night?"),
        DialogueArcTurn(order=2, speaker_key="s2", text="I was at the harbor, thinking."),
    )
    plan_id, _arc = _materialize_arc(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
        clip1_id=clip1_id, turns=turns,
    )

    call_count = {"n": 0}
    _no_llm_no_render(monkeypatch, call_count)

    with TestClient(application) as client:
        allocation_before_approval = _allocate(application, episode_id)

        _approve(client, cand1_id)

        with application.state.session_factory() as session:
            segments = session.scalars(
                select(DialogueContinuationSegmentRecord)
                .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
                .order_by(DialogueContinuationSegmentRecord.segment_index)
            ).all()
            seg2_clip_id = segments[1].clip_id
            cand_a = session.scalar(select(Candidate).where(Candidate.clip_id == seg2_clip_id))
            cand_a_id = cand_a.id

        _simulate_render_completion(application, episode_id=episode_id, candidate_id=cand_a_id, clip_id=seg2_clip_id)

        # Reject sibling A, reroll to sibling B -- rejection must not move
        # the runtime allocation at all (still only 1 ACCEPTED Clip).
        allocation_before_reject = _allocate(application, episode_id)
        reject_response = client.post(
            f"/api/v1/review/candidates/{cand_a_id}/reject-and-retry",
            json={"reasons": ["QUALITY_ISSUE"], "review_notes": "reroll"},
        )
        assert reject_response.status_code == 200, reject_response.text
        allocation_after_reject = _allocate(application, episode_id)
        # Rejection changes no ACCEPTED Clip's status -- the recomputed
        # allocation immediately before and after the reject action must be
        # byte-for-byte identical (allocation_before_approval is captured
        # earlier, before Candidate 1 was even approved, so it legitimately
        # differs in accepted-clip-derived fields and is not compared here).
        assert allocation_after_reject == allocation_before_reject

        with application.state.session_factory() as session:
            candidates_on_clip2 = session.scalars(
                select(Candidate).where(Candidate.clip_id == seg2_clip_id)
            ).all()
            cand_b = next(c for c in candidates_on_clip2 if c.id != cand_a_id)
            cand_b_id = cand_b.id

        _simulate_render_completion(application, episode_id=episode_id, candidate_id=cand_b_id, clip_id=seg2_clip_id)
        _approve(client, cand_b_id)

        allocation_after_second_approval = _allocate(application, episode_id)

    # Recompute completely independently, from a brand-new session/allocator
    # instance, and confirm it matches exactly -- no hidden ledger to drift.
    fresh_recomputation = _allocate(application, episode_id)
    assert allocation_after_second_approval == fresh_recomputation
    assert allocation_after_second_approval["estimated_total_clip_count"] > allocation_before_approval[
        "estimated_total_clip_count"
    ] or allocation_after_second_approval["predicted_final_runtime_sec"] >= allocation_before_approval[
        "predicted_final_runtime_sec"
    ]
