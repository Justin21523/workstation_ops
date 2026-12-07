"""LF2-R4T-F14-B2 -- canonical narrative state must attach to stable
Character/Entity identity, never to local model-facing subject labels
("s1"/"s2") or to the Speaker.key voice/reference-routing namespace those
labels echo. See docs/LF2-R4T-F14-B2-ACCEPTANCE-REPORT.md for the traced
root cause (real production's Speaker.key IS "s1"/"s2"; Entity.key is the
real Character identity "luca"/"alberto" on the same SpeakerBinding row)."""

from __future__ import annotations

from h3_studio.planning.execution_contract import _normalize_local_character_state_keys
from h3_studio.production.speaker_binding import (
    SpeakerBinding,
    build_identity_resolution_map,
    canonical_character_identity,
    resolve_character_identity,
)
from h3_studio.story.packet import _merge_story_state_ledgers


def _binding(speaker_key: str, subject_index: int, entity_key: str) -> SpeakerBinding:
    return SpeakerBinding(
        speaker_key=speaker_key,
        subject_index=subject_index,
        character_label=entity_key,
        entity_key=entity_key,
        picture_slot_indexes=(subject_index,),
        audio_slot_index=subject_index,
    )


def _luca_alberto_bindings() -> tuple[SpeakerBinding, ...]:
    # Mirrors the exact real production shape traced in this batch: Speaker.
    # key ("s2"/"s1") and Entity.key ("alberto"/"luca") are independent
    # namespaces, and subject_index does not correlate with speaker_key text.
    return (
        _binding(speaker_key="s2", subject_index=1, entity_key="alberto"),
        _binding(speaker_key="s1", subject_index=2, entity_key="luca"),
    )


class _FakeLedgerEntry:
    def __init__(self, clip_index: int, normalized_ledgers: dict, candidate=None) -> None:
        self.clip_index = clip_index
        self.context_json = {"normalized_ledgers": normalized_ledgers}
        self.candidate = candidate


class _FakeCandidate:
    def __init__(self, bindings: tuple[SpeakerBinding, ...]) -> None:
        self.clip_spec_json = {"bindings": [b.model_dump(mode="json") for b in bindings]}


# 1/2. Canonical state uses stable internal Character/entity keys; model-
# local s1/s2 cannot become canonical identity on its own.
def test_canonical_character_identity_prefers_entity_key_over_speaker_key() -> None:
    binding = _binding(speaker_key="s1", subject_index=2, entity_key="luca")
    assert canonical_character_identity(binding) == "luca"


def test_local_subject_label_resolves_through_backend_binding_not_kept_as_identity() -> None:
    bindings = _luca_alberto_bindings()
    resolved, unresolved = _normalize_local_character_state_keys(
        {"s1": {"emotional_state": "tense"}, "s2": {"emotional_state": "watchful"}}, bindings
    )
    assert resolved == {"luca": {"emotional_state": "tense"}, "alberto": {"emotional_state": "watchful"}}
    assert unresolved == ()
    assert "s1" not in resolved and "s2" not in resolved


def test_real_speaker_key_also_resolves_to_entity_identity_not_left_as_speaker_key() -> None:
    # LF2-R4T-F14-B2 root cause: even a "correct" speaker_key entry must
    # resolve to the Entity identity, not pass through as the routing key.
    # "s1" is luca's real speaker_key (exact raw match). "subject_2" is a
    # LOCAL model-facing label resolved via subject_index=2, which is also
    # luca in this fixture -- but subject_index and speaker_key text are
    # deliberately uncorrelated (subject_index=1 is alberto's speaker_key
    # "s2"), proving the two resolution paths (exact raw match vs. local-
    # label-via-subject_index) are independent and neither guesses.
    bindings = _luca_alberto_bindings()
    by_raw, by_index = build_identity_resolution_map(bindings)
    assert resolve_character_identity("s1", by_raw, by_index) == "luca"
    assert resolve_character_identity("S1", by_raw, by_index) == "luca"
    assert resolve_character_identity("subject_2", by_raw, by_index) == "luca"
    assert resolve_character_identity("s2", by_raw, by_index) == "alberto"
    assert resolve_character_identity("(subject_1)", by_raw, by_index) == "alberto"


def test_unresolvable_local_label_is_dropped_not_guessed() -> None:
    bindings = _luca_alberto_bindings()
    resolved, unresolved = _normalize_local_character_state_keys(
        {"s1": {"emotional_state": "tense"}, "s9": {"emotional_state": "??"}}, bindings
    )
    assert "luca" in resolved
    assert unresolved == ("s9",)


# 3/4. Left/right/order changes and multi-character ordering cannot change
# identity -- resolution depends only on the binding's own fields.
def test_identity_resolution_is_independent_of_binding_list_order() -> None:
    forward = _luca_alberto_bindings()
    reversed_order = tuple(reversed(forward))
    by_raw_fwd, by_index_fwd = build_identity_resolution_map(forward)
    by_raw_rev, by_index_rev = build_identity_resolution_map(reversed_order)
    assert resolve_character_identity("s1", by_raw_fwd, by_index_fwd) == "luca"
    assert resolve_character_identity("s1", by_raw_rev, by_index_rev) == "luca"


def test_multi_character_ordering_change_remains_safe() -> None:
    bindings = (
        _binding(speaker_key="s3", subject_index=1, entity_key="marco"),
        _binding(speaker_key="s1", subject_index=2, entity_key="luca"),
        _binding(speaker_key="s2", subject_index=3, entity_key="alberto"),
    )
    resolved, unresolved = _normalize_local_character_state_keys(
        {"s2": {"x": 1}, "s3": {"x": 2}, "s1": {"x": 3}}, bindings
    )
    assert set(resolved.keys()) == {"marco", "luca", "alberto"}
    assert unresolved == ()


# 5/6. Ledger merge preserves old-but-still-current state and lets the
# latest approved update supersede older state for the same entity.
def test_ledger_merge_resolves_historical_s1_s2_via_candidate_bindings() -> None:
    bindings = _luca_alberto_bindings()
    candidate = _FakeCandidate(bindings)
    entries = [
        _FakeLedgerEntry(
            12,
            {
                "character_states": [
                    {"entity_key": "s1", "location": "pier"},
                    {"entity_key": "s2", "location": "dock"},
                ],
            },
            candidate=candidate,
        ),
    ]
    merged = _merge_story_state_ledgers(entries)
    keys = {item["entity_key"] for item in merged["character_states"]}
    assert keys == {"luca", "alberto"}
    assert merged.get("unresolved_historical_entities") is None or not merged["unresolved_historical_entities"]


def test_ledger_merge_still_supersedes_and_preserves_across_clips_after_identity_fix() -> None:
    bindings = _luca_alberto_bindings()
    candidate = _FakeCandidate(bindings)
    entries = [
        _FakeLedgerEntry(3, {"character_states": [{"entity_key": "s1", "emotional_state": "guarded"}]}, candidate=candidate),
        _FakeLedgerEntry(4, {"character_states": [{"entity_key": "s2", "location": "dock"}]}, candidate=candidate),
        _FakeLedgerEntry(5, {"character_states": [{"entity_key": "s1", "emotional_state": "relieved"}]}, candidate=candidate),
    ]
    merged = _merge_story_state_ledgers(entries)
    by_entity = {item["entity_key"]: item for item in merged["character_states"]}
    assert by_entity["luca"]["emotional_state"] == "relieved"  # latest wins
    assert by_entity["alberto"]["location"] == "dock"  # not touched by Clip 5, still present


# 7. Relationship state uses stable entity-pair identity.
def test_relationship_state_resolves_entity_pair_identity() -> None:
    bindings = _luca_alberto_bindings()
    candidate = _FakeCandidate(bindings)
    entries = [
        _FakeLedgerEntry(
            5,
            {"relationship_states": [{"entity_a": "s1", "entity_b": "s2", "current_tension": "unspoken debt"}]},
            candidate=candidate,
        ),
    ]
    merged = _merge_story_state_ledgers(entries)
    assert len(merged["relationship_states"]) == 1
    item = merged["relationship_states"][0]
    assert {item["entity_a"], item["entity_b"]} == {"luca", "alberto"}


def test_unresolvable_historical_entity_is_reported_not_silently_dropped() -> None:
    bindings = _luca_alberto_bindings()
    candidate = _FakeCandidate(bindings)
    entries = [
        _FakeLedgerEntry(6, {"character_states": [{"entity_key": "s9", "location": "unknown"}]}, candidate=candidate),
    ]
    merged = _merge_story_state_ledgers(entries)
    assert merged["character_states"] == []
    assert merged["unresolved_historical_entities"][0]["raw_entity_key"] == "s9"


# 8/9/10. Rejected/unapproved Candidates cannot update state; only approved
# actual ending evidence can (architectural: _merge_story_state_ledgers only
# ever consumes StoryLedgerEntry rows, which candidate_approval.py only ever
# writes inside the approval transaction -- verified here at the packet
# layer: entries not passed in have no effect, and nothing here reads
# ClipSpec.planned_ending_state directly).
def test_merge_never_fabricates_state_beyond_the_entries_it_is_given() -> None:
    assert _merge_story_state_ledgers([]) == {
        "character_states": [],
        "relationship_states": [],
        "prop_states": [],
        "scene_temporal_state": {},
    }


# 11/12/13. Authored baseline and current state remain separate; current
# knowledge supplements baseline; future authored knowledge never leaks in.
def test_canonical_current_state_is_additive_never_overwrites_authored_baseline() -> None:
    # LF2-R4T-F14-B3-3: character knowledge now sources exclusively from
    # StoryMemory.character_knowledge (richer, epistemic_status-aware),
    # not the ledger's plain knowledge list -- see the F14-B3-3 acceptance
    # report sec. 15 for why that duplication was removed.
    from h3_studio.story.packet import _compact_creative_authority

    value = {
        "characters": {
            "Luca": {"core_desire": "belong again", "known_facts": ["harbor tariffs changed"], "secrets": ["owes Marco"]},
        },
        "relationships": [],
    }
    ledgers = {"character_states": [{"entity_key": "luca", "emotional_state": "tense"}]}
    story_memory = {
        "character_knowledge": {
            "luca": [{"epistemic_status": "WAS_TOLD", "fact_summary": "Marco is in town"}],
        },
    }
    result = _compact_creative_authority(
        value, relevant_keys={"Luca"}, current_state_ledgers=ledgers, story_memory=story_memory
    )
    luca = result["characters"]["Luca"]
    # Authored baseline untouched.
    assert luca["core_desire"] == "belong again"
    assert luca["known_facts"] == ["harbor tariffs changed"]
    assert luca["secrets"] == ["owes Marco"]
    # Current state additive, separately labeled -- never merged into the
    # authored fields, and the authored secrets/unknown_facts (future-
    # authored knowledge) never appear inside canonical_current_state.
    assert luca["canonical_current_state"]["emotional_state"] == "tense"
    assert luca["canonical_current_state"]["knowledge"] == [
        {"epistemic_status": "WAS_TOLD", "fact_summary": "Marco is in town"}
    ]
    # LF2-R4T-F14-B3-4: authority is a single section-level declaration
    # (canonical_current_state_authority), not repeated per item.
    assert result["canonical_current_state_authority"] == "APPROVED_CANONICAL_CURRENT_STATE"
    assert "authority" not in luca["canonical_current_state"]
    assert "secrets" not in luca["canonical_current_state"]
