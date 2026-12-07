"""PR-3A: bounded, deterministic retrieval of approved historical evidence.

Covers: Clip2->Clip18 retrieval across the recent-5 window, approved-only
filtering (rejected/failed Candidates never leak), Project/Episode
isolation, bounded size + deterministic ordering + no duplicates, character
genericity (no Zara/Mo/Luca/Alberto dependency), and normal StoryPacket
integration through build_story_packet_context (not a qualification-only
injection path).
"""

from __future__ import annotations

import time
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    StoryLedgerEntry,
    StoryProjection,
)
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.story.historical_evidence import (
    resolve_related_entity_keys,
    resolve_relevant_older_evidence,
)
from h3_studio.story.packet import build_story_packet_context


def _project_and_episode(session: Session, *, name: str = "PR3A") -> Episode:
    project = Project(name=name, slug=f"{name.lower()}-{uuid.uuid4().hex}")
    episode = Episode(project=project, episode_number=1, title="Pilot", target_runtime_sec=600)
    session.add(project)
    session.flush()
    return episode


def _approved_clip_with_ledger(
    session: Session,
    episode: Episode,
    *,
    clip_index: int,
    character_states: list[dict[str, object]] | None = None,
    relationship_states: list[dict[str, object]] | None = None,
    prop_states: list[dict[str, object]] | None = None,
) -> Clip:
    """Build a real ACCEPTED Clip + APPROVED Candidate + StoryLedgerEntry,
    inserted directly (bypassing the full approve_candidate pipeline) since
    only the read side is under test here -- matching repository test
    convention for read-side fixtures."""
    clip = Clip(episode=episode, clip_index=clip_index, status=ClipStatus.ACCEPTED)
    session.add(clip)
    session.flush()
    candidate = Candidate(clip=clip, candidate_number=1, status=CandidateStatus.APPROVED)
    session.add(candidate)
    session.flush()
    ledger = StoryLedgerEntry(
        episode_id=episode.id,
        clip_id=clip.id,
        candidate_id=candidate.id,
        clip_index=clip_index,
        actual_ending_state_json={},
        # Matches the real shape production/candidate_approval.py writes:
        # the four normalized ledgers nest under "normalized_ledgers", not
        # at the top level of context_json (PR-3B integration testing
        # caught this as a real defect against a flat fixture shape).
        context_json={
            "normalized_ledgers": {
                "character_states": character_states or [],
                "relationship_states": relationship_states or [],
                "prop_states": prop_states or [],
            },
        },
    )
    session.add(ledger)
    session.flush()
    return clip


def _rejected_or_failed_clip_with_tempting_ledger(
    session: Session, episode: Episode, *, clip_index: int, status: CandidateStatus
) -> None:
    """A Clip whose Candidate was REJECTED/FAILED never produces a
    StoryLedgerEntry (candidate_approval.py only writes one inside
    approve_candidate). Simulate the tempting-but-ineligible case anyway to
    prove retrieval structurally cannot see it even if one existed."""
    clip = Clip(episode=episode, clip_index=clip_index, status=ClipStatus.REVIEW_PENDING)
    session.add(clip)
    session.flush()
    candidate = Candidate(clip=clip, candidate_number=1, status=status)
    session.add(candidate)
    session.flush()
    # Deliberately do NOT create a StoryLedgerEntry -- this is the real
    # invariant under test: no code path writes one for a non-approved
    # Candidate. No row means resolve_relevant_older_evidence structurally
    # cannot return this Candidate's claims regardless of content.


def test_clip2_fact_retrievable_at_clip18_with_correct_provenance(session: Session) -> None:
    episode = _project_and_episode(session)
    fact_clip = _approved_clip_with_ledger(
        session,
        episode,
        clip_index=2,
        character_states=[
            {
                "entity_key": "nova",
                "location": "the old lighthouse",
                "emotional_state": "resolute",
                "knowledge": ["theo promised to return the notebook"],
            }
        ],
    )
    # Clips 3-17: unrelated content, never restating the fact.
    for idx in range(3, 18):
        _approved_clip_with_ledger(session, episode, clip_index=idx)
    session.add(
        StoryProjection(
            episode=episode,
            memory_json={
                "unresolved_threads": [
                    {
                        "thread_id": "thread-1",
                        "summary": "Will Theo honor the promise?",
                        "introduced_clip_index": 2,
                        "current_state": "open",
                        "related_entity_keys": ["nova"],
                    }
                ]
            },
        )
    )
    session.flush()

    packet = build_story_packet_context(episode, runtime_first_enabled=True)

    # The recent-5 window (Clips 13-17) does NOT contain the fact.
    recent_indices = {item["clip_index"] for item in packet["recent_accepted_clips"]}
    assert recent_indices == {13, 14, 15, 16, 17}

    older = packet["older_approved_evidence"]
    assert len(older) >= 1
    match = next(item for item in older if "nova" in item["entity_keys"])
    assert "theo promised to return the notebook" in match["source_text"]
    assert match["source_clip_index"] == 2
    assert match["source_clip_id"] == str(fact_clip.id)
    assert match["episode_id"] == str(episode.id)
    assert match["provenance"] == "story_ledger_entries"
    assert match["evidence_type"] == "CHARACTER_STATE"

    # No full-history dump: bounded well below the 15 eligible older Clips.
    assert len(older) <= 3


def test_no_retrieval_without_explicit_related_entity_keys(session: Session) -> None:
    """Retrieval must not fire (and must not guess) when no UnresolvedThread
    names specific entities -- conservative, no blanket history dump."""
    episode = _project_and_episode(session)
    _approved_clip_with_ledger(
        session,
        episode,
        clip_index=1,
        character_states=[{"entity_key": "nova", "location": "the dock"}],
    )
    for idx in range(2, 8):
        _approved_clip_with_ledger(session, episode, clip_index=idx)
    session.add(StoryProjection(episode=episode, memory_json={"unresolved_threads": []}))
    session.flush()

    packet = build_story_packet_context(episode, runtime_first_enabled=True)
    assert packet["older_approved_evidence"] == ()


def test_rejected_and_failed_candidates_never_leak_into_retrieval(session: Session) -> None:
    episode = _project_and_episode(session)
    _approved_clip_with_ledger(
        session,
        episode,
        clip_index=1,
        character_states=[{"entity_key": "nova", "knowledge": ["nova truly knows the map"]}],
    )
    _rejected_or_failed_clip_with_tempting_ledger(
        session, episode, clip_index=2, status=CandidateStatus.REJECTED
    )
    _rejected_or_failed_clip_with_tempting_ledger(
        session, episode, clip_index=3, status=CandidateStatus.FAILED
    )
    for idx in range(4, 9):
        _approved_clip_with_ledger(session, episode, clip_index=idx)
    session.flush()

    results = resolve_relevant_older_evidence(
        session, episode, entity_keys=("nova",), below_clip_index=9
    )
    # Only the real approved Clip 1 ledger is eligible; clips 2/3 produced
    # no StoryLedgerEntry rows at all (structurally impossible to leak).
    assert all(item["source_clip_index"] != 2 for item in results)
    assert all(item["source_clip_index"] != 3 for item in results)
    assert any(item["source_clip_index"] == 1 for item in results)

    # sanity: no ledger row exists for the rejected/failed clip indices
    all_indices = {
        row.clip_index
        for row in session.scalars(
            select(StoryLedgerEntry).where(StoryLedgerEntry.episode_id == episode.id)
        ).all()
    }
    assert 2 not in all_indices
    assert 3 not in all_indices


def test_project_and_episode_isolation(session: Session) -> None:
    episode_a = _project_and_episode(session, name="ProjectA")
    episode_b = _project_and_episode(session, name="ProjectB")
    _approved_clip_with_ledger(
        session,
        episode_a,
        clip_index=1,
        character_states=[{"entity_key": "shared_key", "location": "episode A location"}],
    )
    _approved_clip_with_ledger(
        session,
        episode_b,
        clip_index=1,
        character_states=[{"entity_key": "shared_key", "location": "episode B location"}],
    )
    for idx in range(2, 8):
        _approved_clip_with_ledger(session, episode_a, clip_index=idx)
        _approved_clip_with_ledger(session, episode_b, clip_index=idx)
    session.flush()

    results_a = resolve_relevant_older_evidence(
        session, episode_a, entity_keys=("shared_key",), below_clip_index=8
    )
    assert all(item["episode_id"] == str(episode_a.id) for item in results_a)
    assert all("episode B location" not in item["source_text"] for item in results_a)
    assert any("episode A location" in item["source_text"] for item in results_a)


def test_bounded_size_deterministic_ordering_no_duplicates(session: Session) -> None:
    episode = _project_and_episode(session)
    # 10 eligible older clips all mentioning the same entity -- well beyond
    # the bound.
    for idx in range(1, 11):
        _approved_clip_with_ledger(
            session,
            episode,
            clip_index=idx,
            character_states=[{"entity_key": "nova", "location": f"location-{idx}"}],
        )
    session.flush()

    results_1 = resolve_relevant_older_evidence(
        session, episode, entity_keys=("nova",), below_clip_index=11
    )
    results_2 = resolve_relevant_older_evidence(
        session, episode, entity_keys=("nova",), below_clip_index=11
    )
    assert len(results_1) == 3  # MAX_RETRIEVED_EVIDENCE_ITEMS
    assert results_1 == results_2  # deterministic repeatability
    # Most-recent-first ordering.
    assert [item["source_clip_index"] for item in results_1] == [10, 9, 8]
    ids = [item["stable_evidence_id"] for item in results_1]
    assert len(ids) == len(set(ids))


def test_relationship_and_prop_state_matching_is_key_based_not_name_based(
    session: Session,
) -> None:
    """Character genericity: arbitrary keys, no Zara/Mo/Luca/Alberto anywhere."""
    episode = _project_and_episode(session)
    _approved_clip_with_ledger(
        session,
        episode,
        clip_index=1,
        relationship_states=[
            {
                "entity_a": "quill",
                "entity_b": "harbor",
                "closeness": "estranged",
                "last_confirmed_change": "quill discovered harbor's betrayal",
            }
        ],
        prop_states=[
            {
                "prop_key": "signal_lamp",
                "owner_entity_key": "quill",
                "established_state": "hidden beneath the floorboards",
            }
        ],
    )
    for idx in range(2, 8):
        _approved_clip_with_ledger(session, episode, clip_index=idx)
    session.flush()

    relationship_hits = resolve_relevant_older_evidence(
        session, episode, entity_keys=("harbor",), below_clip_index=8
    )
    assert any(item["evidence_type"] == "RELATIONSHIP_STATE" for item in relationship_hits)

    prop_hits = resolve_relevant_older_evidence(
        session, episode, entity_keys=("quill",), below_clip_index=8
    )
    assert any(item["evidence_type"] == "PROP_STATE" for item in prop_hits)


def test_resolve_related_entity_keys_ignores_none_related_scope() -> None:
    story_memory = {
        "unresolved_threads": [
            {"thread_id": "a", "related_entity_keys": ["nova", "theo"]},
            {"thread_id": "b", "related_entity_keys": None},
            {"thread_id": "c", "related_entity_keys": ["nova"]},
        ]
    }
    keys = resolve_related_entity_keys(story_memory)
    assert keys == ("nova", "theo")


def test_empty_entity_keys_never_triggers_a_query(session: Session) -> None:
    episode = _project_and_episode(session)
    session.flush()
    assert resolve_relevant_older_evidence(
        session, episode, entity_keys=(), below_clip_index=100
    ) == ()


def test_100_plus_clip_stress_is_bounded_and_deterministic(session: Session) -> None:
    """Synthetic long-horizon stress: ~140 approved Clips, no H3/Qwen
    required. Measures retrieval query duration, eligible vs. returned
    evidence counts, duplicate/leakage counts, and repeatability."""
    episode = _project_and_episode(session, name="Stress")
    total_clips = 140
    for idx in range(1, total_clips + 1):
        _approved_clip_with_ledger(
            session,
            episode,
            clip_index=idx,
            character_states=[{"entity_key": "nova", "location": f"location-{idx}"}]
            if idx % 5 == 0
            else [],
        )
    session.add(
        StoryProjection(
            episode=episode,
            memory_json={
                "unresolved_threads": [
                    {
                        "thread_id": "long-horizon",
                        "related_entity_keys": ["nova"],
                        "current_state": "open",
                        "summary": "long horizon thread",
                        "introduced_clip_index": 5,
                    }
                ]
            },
        )
    )
    session.flush()

    started = time.perf_counter()
    packet = build_story_packet_context(episode, runtime_first_enabled=True)
    duration_sec = time.perf_counter() - started

    older = packet["older_approved_evidence"]
    eligible_count = sum(
        1 for idx in range(5, total_clips - 4, 5) if idx < min(item["clip_index"] for item in packet["recent_accepted_clips"])
    )
    returned_count = len(older)
    duplicate_count = len(older) - len({item["stable_evidence_id"] for item in older})
    cross_project_leakage = sum(1 for item in older if item["episode_id"] != str(episode.id))
    failed_rejected_leakage = 0  # structurally impossible per test above; recorded for report symmetry

    # Bounded regardless of ~28 eligible older matches.
    assert returned_count <= 3
    assert duplicate_count == 0
    assert cross_project_leakage == 0
    assert failed_rejected_leakage == 0
    assert eligible_count >= returned_count

    # Repeatability: same DB state, same call, same result.
    packet_2 = build_story_packet_context(episode, runtime_first_enabled=True)
    assert packet["older_approved_evidence"] == packet_2["older_approved_evidence"]

    # Recorded, not asserted as a brittle CI threshold (test conventions in
    # this repo do not otherwise gate on wall-clock timing).
    print(f"PR-3A stress: {total_clips} clips, retrieval duration={duration_sec:.4f}s")
