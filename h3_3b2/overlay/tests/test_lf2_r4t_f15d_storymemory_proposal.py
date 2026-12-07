"""LF2-R4T-F15-D sec.9-11: Planner-proposed StoryMemory deltas.

Reuses ConfirmedMemoryDeltaInput exactly (no parallel memory model). A
proposal is creative DATA persisted on the Candidate for review visibility;
it is NEVER itself canonical -- only the pre-existing, separate
CandidateApproveRequest.confirmed_memory_deltas argument can promote
anything to real StoryMemory. These tests are pure schema/compiler-level
(no DB, no HTTP) -- proving the field survives LLMClipProposal ->
compile_llm_proposal -> ExecutableClipSpec unmodified and is never itself
read as confirmation.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from test_lf2_r4t_f14b3_2_approval_wiring import (
    _CLIP_SPEC_JSON,
    _KNOWLEDGE_DELTA,
    _approve_body,
    _make_app,
    _memory_events,
    _seed_candidate,
    _story_memory,
)

from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.schemas import LLMClipProposal, StoryPacket
from h3_studio.production.speaker_binding import SpeakerBinding
from h3_studio.story.schemas import ConfirmedKnowledgeDelta, ConfirmedThreadDelta


def _bindings() -> tuple[SpeakerBinding, ...]:
    return (SpeakerBinding(speaker_key="luca", subject_index=1, character_label="Luca", audio_slot_index=1),)


def _packet() -> StoryPacket:
    return StoryPacket(
        episode_title="Episode A",
        act_title="Act A",
        scene_title="Harbor Scene",
        beat_title="Beat A",
        current_act={"id": "act-a"},
        current_scene={"id": "scene-a"},
        current_beat={
            "id": "beat-a",
            "required_events": [],
            "min_clip_budget": 3,
            "target_clip_budget": 4,
            "max_clip_budget": 5,
        },
        goal="Advance the beat",
        conflict="Hesitation",
        required_change="Move forward",
        current_temporal_authority={"time_of_day": "late golden hour", "lighting_phase": "golden hour"},
        valid_speakers=("luca",),
        clip_planning_envelope={"temporal_transition_authorized": False},
        beat_execution_plan={
            "accepted_clip_count": 0, "min_clip_budget": 3, "target_clip_budget": 4,
            "max_clip_budget": 5, "required_events_remaining": [],
        },
    )


def _proposal(**overrides: object) -> LLMClipProposal:
    values: dict[str, object] = {
        "purpose": "advance",
        "story_intent": "Luca notices something new about Alberto.",
        "style": "cinematic",
        "continuity": "continue",
        "camera": "medium",
        "actions": "Luca looks at Alberto and pauses.",
        "audio": "harbor ambience",
        "ending_state": "Luca and Alberto stand quietly.",
    }
    values.update(overrides)
    return LLMClipProposal(**values)


def _knowledge_delta(**overrides: object) -> ConfirmedKnowledgeDelta:
    base: dict[str, object] = dict(
        operation="CREATE",
        entity_key="luca",
        epistemic_status="KNOWS_TRUE",
        fact_summary="Alberto built a telescope.",
        evidence_source="DIALOGUE_TURN",
        evidence_detail="Alberto tells Luca about the telescope in this Clip's dialogue.",
        evidence_dialogue_turn_order=1,
    )
    base.update(overrides)
    return ConfirmedKnowledgeDelta(**base)


def test_proposed_memory_deltas_survive_compilation_unmodified() -> None:
    delta = _knowledge_delta()
    proposal = _proposal(proposed_memory_deltas=(delta,))
    spec = compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())
    assert len(spec.proposed_memory_deltas) == 1
    compiled = spec.proposed_memory_deltas[0]
    assert compiled.fact_summary == "Alberto built a telescope."
    assert compiled.entity_key == "luca"
    assert compiled.kind == "KNOWLEDGE_DELTA"


def test_no_proposed_memory_deltas_is_the_default_empty_tuple() -> None:
    proposal = _proposal()
    spec = compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())
    assert spec.proposed_memory_deltas == ()


def test_proposed_memory_deltas_never_conflated_with_confirmation_mechanism() -> None:
    """A proposal is inert data on the spec -- it must never be confused
    with the separate, existing confirmed_memory_deltas confirmation
    mechanism (a different field entirely, only present on
    CandidateApproveRequest, never on ClipSpec/ExecutableClipSpec)."""
    delta = _knowledge_delta()
    proposal = _proposal(proposed_memory_deltas=(delta,))
    spec = compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())
    assert not hasattr(spec, "confirmed_memory_deltas")


def test_multiple_proposed_deltas_of_different_kinds_all_survive() -> None:
    knowledge = _knowledge_delta()
    thread = ConfirmedThreadDelta(
        operation="CREATE",
        summary="Will Luca tell Alberto about school?",
        status="OPEN",
        priority="MEDIUM",
        evidence_source="DIALOGUE_TURN",
        evidence_detail="Luca hesitates when Alberto asks about school in this Clip.",
        evidence_dialogue_turn_order=1,
    )
    proposal = _proposal(proposed_memory_deltas=(knowledge, thread))
    spec = compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())
    kinds = {item.kind for item in spec.proposed_memory_deltas}
    assert kinds == {"KNOWLEDGE_DELTA", "THREAD_DELTA"}


def test_reviewer_selects_stable_proposal_id_and_next_memory_sees_it(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    candidate_id = uuid.uuid4()
    spec = {**_CLIP_SPEC_JSON, "proposed_memory_deltas": [_KNOWLEDGE_DELTA]}
    episode_id = _seed_candidate(application, candidate_id, clip_spec_json=spec)

    with TestClient(application) as client:
        draft = client.get(f"/api/v1/review/candidates/{candidate_id}/approval-draft")
        assert draft.status_code == 200, draft.text
        proposals = draft.json()["proposed_memory_deltas"]
        assert len(proposals) == 1
        proposal_id = proposals[0]["proposal_id"]
        approved = client.post(
            f"/api/v1/review/candidates/{candidate_id}/approve-and-continue",
            json=_approve_body(confirmed_memory_proposal_ids=[proposal_id]),
        )
    assert approved.status_code == 200, approved.text
    assert len(_memory_events(application, candidate_id)) == 1
    assert _story_memory(application, episode_id)["character_knowledge"]["alberto"][0][
        "fact_summary"
    ] == "Marco knows astronomy"


def test_unselected_proposal_has_zero_memory_effect(tmp_path: Path) -> None:
    """PR-3B sec.19: not canonicalized != evidence lost. An unselected
    proposal must produce zero MEMORY_DELTA_CONFIRMED events and leave
    StoryMemory untouched, but the Clip's StoryLedgerEntry (PR-3A's
    historical-evidence source) must still be written normally -- the two
    systems are complementary, not coupled."""
    from sqlalchemy import select

    from h3_studio.db.models import Clip, StoryLedgerEntry

    application = _make_app(tmp_path)
    candidate_id = uuid.uuid4()
    spec = {**_CLIP_SPEC_JSON, "proposed_memory_deltas": [_KNOWLEDGE_DELTA]}
    episode_id = _seed_candidate(application, candidate_id, clip_spec_json=spec)

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/review/candidates/{candidate_id}/approve-and-continue",
            json=_approve_body(),
        )
    assert response.status_code == 200, response.text
    assert _memory_events(application, candidate_id) == []
    assert _story_memory(application, episode_id).get("character_knowledge", {}) == {}

    with application.state.session_factory() as session:
        clip = session.scalar(select(Clip).where(Clip.episode_id == episode_id))
        ledger = session.scalar(select(StoryLedgerEntry).where(StoryLedgerEntry.clip_id == clip.id))
        assert ledger is not None


def test_unselected_proposal_evidence_still_retrievable_via_pr3a(tmp_path: Path) -> None:
    """PR-3B sec.20: an unselected memory proposal does not prevent this
    Clip's approved evidence (which is independent of any delta -- it comes
    from actual_ending_state, always written) from being retrievable later
    via PR-3A's historical_evidence resolver. The two systems are
    complementary, not coupled. Tests the actual ledger evidence approval
    generates, not the unconfirmed proposal's own text (that text is never
    represented in StoryLedgerEntry unless the delta is confirmed)."""
    from sqlalchemy import select

    from h3_studio.db.models import Clip, Episode
    from h3_studio.story.historical_evidence import resolve_relevant_older_evidence

    application = _make_app(tmp_path)
    candidate_id = uuid.uuid4()
    spec = {**_CLIP_SPEC_JSON, "proposed_memory_deltas": [_KNOWLEDGE_DELTA]}
    episode_id = _seed_candidate(application, candidate_id, clip_spec_json=spec)

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/review/candidates/{candidate_id}/approve-and-continue",
            json=_approve_body(
                actual_ending_state={
                    "location": "harbor pier",
                    "character_states": {"alberto": {"pose": "watching the tide"}},
                },
            ),
        )
    assert response.status_code == 200, response.text
    assert _memory_events(application, candidate_id) == []  # proposal remained unselected

    with application.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        clip = session.scalar(select(Clip).where(Clip.episode_id == episode_id))
        results = resolve_relevant_older_evidence(
            session, episode, entity_keys=("alberto",), below_clip_index=clip.clip_index + 1,
        )
    assert any(
        item["evidence_type"] == "CHARACTER_STATE" and "harbor pier" in item["source_text"]
        for item in results
    )
